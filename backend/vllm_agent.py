# agent.py
import os
import re
import time
import json
import base64
import urllib
import logging
import hashlib
import requests
import threading
import db_process
import pandas as pd
from pathlib import Path
from openai import OpenAI
from opencc import OpenCC
from flask_cors import CORS
from dotenv import load_dotenv
from translate import translation
from datetime import date, datetime
from generate_chart import generate_chart
from typing import List, Callable, Generator
from concurrent.futures import ThreadPoolExecutor
from werkzeug.middleware.proxy_fix import ProxyFix
from flask import Flask, request, jsonify, Response
from transformers.utils import logging as hf_logging
from sqlalchemy import create_engine, text as sql_text
from collections import defaultdict, deque, OrderedDict
from erp_process import erp_query, erp_analysis, fetch_erp_data_from_url
from report_analysis import generate_report_data_info, report_analysis_stream
from general_analysis import generate_general_data_info, general_analysis_stream

# ============================================================================================================================================================================= #

# ================================================================================== 1. 初始化 ================================================================================== #
# logging initization
logging.basicConfig(
    level=logging.INFO, 
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("agent")

# ================= # 
app = Flask(__name__)
CORS(app)
app.config["JSON_AS_ASCII"] = False
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)
executor = ThreadPoolExecutor(max_workers=4)
os.environ["TRANSFORMERS_VERBOSITY"] = "error"
hf_logging.set_verbosity_error()


# ============================================================================================================================================================================= #

# ================================================================================== 2. 設定 ================================================================================== #

# ----------------- 定義讀取檔案函式 --------------------- # 
def read(path: Path) -> str | None:
    """讀取檔案內容，增加詳細日誌"""
    try:
        if not path.exists():
            logger.error("file D.N.E: %s", path)
            return None
        content = path.read_text("utf-8")
        logger.info("File Read Successful: %s", path)
        return content
    except Exception as e:
        logger.error("File Read Failed %s: %s", path, e)
        return None
    


# ------------------------------------------------------ # 

# ----------------- 優化配置 --------------------- # 
load_dotenv()
erp_session_lock = threading.Lock()
# ---------------------------------------------- # 

# ------------------- 資料庫資訊與連線 ----------------------- #
# database connection

db_log_server = os.getenv("DB_LOG_SERVER")
db_log_user = os.getenv("DB_LOG_USER")
db_log_password = urllib.parse.quote_plus(os.getenv("DB_LOG_PASSWORD"))
db_main_server = os.getenv("DB_MAIN_SERVER")
db_main_user =  os.getenv("DB_MAIN_USER")
db_main_password = urllib.parse.quote_plus(os.getenv("DB_MAIN_PASSWORD"))


DB_CONN_STRINGS = {
    "table_1": f"mssql+pyodbc://{db_main_user}:{db_main_password}@{db_main_server}/table_1?driver=ODBC+Driver+17+for+SQL+Server",
    "table_2": f"mssql+pyodbc://{db_main_user}:{db_main_password}@{db_main_server}/table_2?driver=ODBC+Driver+17+for+SQL+Server",
    "table_3": f"mssql+pyodbc://{db_main_user}:{db_main_password}@{db_main_server}/table_3?driver=ODBC+Driver+17+for+SQL+Server",
    "LOG_table": f"mssql+pyodbc://{db_log_user}:{db_log_password}@{db_log_server}/LOG_table?driver=ODBC+Driver+17+for+SQL+Server",
}

ENGINES = {
    "table_1": create_engine(DB_CONN_STRINGS["table_1"], pool_pre_ping=True),
    "table_2":  create_engine(DB_CONN_STRINGS["table_2"], pool_pre_ping=True),
    "table_3":  create_engine(DB_CONN_STRINGS["table_3"], pool_pre_ping=True),
}

log_db_engine = create_engine(DB_CONN_STRINGS["LOG_table"], pool_pre_ping=True)

# --------------------------------------------------------- # 

# erpcore connection
erp_account = os.getenv("ERP_ACCOUNT")
erp_password = urllib.parse.quote_plus(os.getenv("ERP_PASSWORD"))

# ------------------- 導入資訊檔案 ------------------- #
BASE_DIR = Path(os.getenv("BASE_DIR"))
db1_SCHEMA_PATHS = {"db1": BASE_DIR / os.getenv("db1_SCHEMA_PATH")}
db2_SCHEMA_PATHS = {"db2": BASE_DIR / os.getenv("db2_SCHEMA_PATH")}
db3_SCHEMA_PATHS = {"db3": BASE_DIR / os.getenv("db3_SCHEMA_PATH")}

COMPANY_QA_PATH = BASE_DIR / os.getenv("COMPANY_QA_PATH")
SYNTAX_EXAMPLES_PATH = BASE_DIR / os.getenv("SYNTAX_EXAMPLES_PATH")
OVERTIME_APPLICATION_FORM_PATH = BASE_DIR / os.getenv("OVERTIME_APPLICATION_FORM_PATH")
OVERTIME_APPLICATION_FORM_EXAMPLE_PATH = BASE_DIR / os.getenv("OVERTIME_APPLICATION_FORM_EXAMPLE_PATH")

logger.info("載入 公司資訊、Schemas與範例…")
COMPANY_QA = pd.read_excel(COMPANY_QA_PATH)
SYNTAX_EXAMPLES = read(SYNTAX_EXAMPLES_PATH)


FILES_REGISTRY = {
    # 欲顯示在前端 下載/預覽 的檔案清單
}

# ----------------------------------------------- # 

# ------------------- 模型路徑 ------------------- #

MODEL_MAP = {
    "Qwen3-30B-Instruct": {
        "real_name": "Qwen3-30B-Instruct",
        "base_url": "http://localhost:8000/v1"
    },
    "Qwen3-4B-Instruct": {
        "real_name": "Qwen3-4B-Instruct",
        "base_url": "http://localhost:8001/v1"
    }
}

# ----------------------------------------------- # 

# 對話歷史 
CONVERSATIONS = defaultdict(lambda: defaultdict(lambda: {
    "history": deque(maxlen=20),
    "told_jokes_ids": set(),
    "uploaded_filenames": []
}))

# 增強快取系統
CACHE_MAX_SIZE = 200  # 增加快取大小
RESPONSE_CACHE = OrderedDict()
PATTERN_CACHE = {}  # 模式快取

ALLOWED_ACTIONS_BY_MODE = {
    "chat": {"general_chat", "translation", "company_info", "secret", "rag_erp"},
    "da":   {"analysis_with_chart", "report_analysis", "generate_chart", "general_chat"},
    "db":   {"database_query", "metadata_query", "generate_chart", "general_chat"},
    "erp":  {"erp_query", "erp_analysis", "general_chat"},
}
MODE_LABELS = {"chat": "一般聊天", "da": "資料分析", "db": "資料庫", "erp": "ERP 報表"}

# ============================================================================== 導入tools 的 md ============================================================================== #
SMART_SQL_GENERATOR = read(BASE_DIR / os.getenv("PROMPT_SQL_GENERATOR"))
HANDLE_TRANSLATION_REQUEST = read(BASE_DIR / os.getenv("PROMPT_TRANSLATION"))
GET_COMPANY_CONTEXT_ANSWER = read(BASE_DIR / os.getenv("PROMPT_COMPANY_CONTEXT"))
REPORT_ANALYSIS_STREAM = read(BASE_DIR / os.getenv("PROMPT_REPORT_ANALYSIS"))
GENERAL_ANALYSIS_STREAM = read(BASE_DIR / os.getenv("PROMPT_GENERAL_ANALYSIS"))
ERP_QUERY = read(BASE_DIR / os.getenv("PROMPT_ERP_QUERY"))
ERP_ANALYSIS = read(BASE_DIR / os.getenv("PROMPT_ERP_ANALYSIS"))
GENERATE_CHART = read(BASE_DIR / os.getenv("PROMPT_GENERATE_CHART"))

# ============================================================================================================================================================================= #
def get_loaded_schemas(schemas):
    """載入資料庫資料表資訊"""
    merged_schemas = {}
    for db_name, file_path in schemas.items():
        if file_path.exists():
            try:
                content = json.loads(file_path.read_text("utf-8"))
                merged_schemas[db_name] = content
            except Exception as e:
                logger.error(f"讀取 Schema {db_name} 失敗: {e}")
                merged_schemas[db_name] = {}
        
        else:
            logger.warning(f"Schema 檔案不存在: {file_path}")
            merged_schemas[db_name] = {}

    return merged_schemas

def get_llm_client(model_name):

    # 預設使用 30B
    config = MODEL_MAP.get(model_name, MODEL_MAP["Qwen3-30B-Instruct"])
    
    client = OpenAI(
        base_url=config["base_url"],
        api_key="EMPTY"  # vLLM 本地部署不需要 Key
    )
    return client, config["real_name"]

def login_to_erp(account=erp_account, password=erp_password):
    """
    模擬瀏覽器發送 JSON API 登入請求。
    """
    # 從 cURL 中發現的 API 端點
    api_login_url = os.getenv("ERP_BASE_URL") + "/api/Login"
    # 登入頁面的 URL，用於獲取初始 cookie 和作為 Referer
    login_page_url = os.getenv("ERP_BASE_URL") + "/login?ReturnUrl=/"

    session = requests.Session()
    session.headers.update({
        'Accept': 'application/json',
        'Accept-Language': 'zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7',
        'Connection': 'keep-alive',
        'Content-Type': 'application/json',
        'Origin': os.getenv('ERP_BASE_URL'),
        'Referer': login_page_url,
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36'
    })

    try:
        # 步驟 1: 先訪問一次登入頁，讓 session 獲取伺服器設定的初始 cookie
        logger.info(f"正在訪問登入頁 {login_page_url} 以初始化 Session...")
        session.get(login_page_url, timeout=10)
        
        # 步驟 2: 根據 cURL --data-raw 的內容，構建完全一致的 JSON payload
        payload = {"UserId": account, "PassWord": password }

        # 步驟 3: 發送 POST 請求到 API 端點
        logger.info(f"正在向 API 端點 {api_login_url} 發送 JSON 登入請求...")
        post_response = session.post(api_login_url, json=payload, timeout=10)
        
        # 步驟 4: 驗證是否登入成功
        if post_response.ok: 

            response_text = post_response.text
            if "error" not in response_text.lower() and "invalid" not in response_text.lower():
                logger.info(f"ERP API 登入成功！Session 已建立。狀態碼: {post_response.status_code}")
                # 登入成功後，session 物件中會自動儲存伺服器回傳的認證 cookie
                return session
            else:
                logger.error(f"API 回應表示登入失敗。狀態碼: {post_response.status_code}, 回應: {response_text[:200]}")
                return None
        else:
            logger.error(f"ERP API 登入請求失敗。狀態碼: {post_response.status_code}, 回應: {post_response.text[:200]}")
            return None

    except requests.exceptions.RequestException as e:
        logger.error(f"連線至 ERP 時發生網路錯誤: {e}")
        return None
    except Exception as e:
        logger.error(f"登入 ERP 過程發生未知錯誤: {e}")
        return None

def initialize_erp_session(session: dict):
    new_session = login_to_erp()
    session["ERP_SESSION"] = new_session
    return new_session

# ---------- 3. 共用工具 ---------- #
def get_cache_key(*args) -> str:
    """生成快取鍵值"""
    combined = str(args)
    return hashlib.md5(combined.encode()).hexdigest()[:16]

def history_block(hist: list[dict], n: int=8, with_bullets: bool = True) -> str:
    try:
        prefix = "- " if with_bullets else ""
        return "\n".join(f"{prefix}{h.get('role','?')}: {h.get('content','')}" for h in hist[-n:])
    except Exception:
        return ""

# 快取和記憶管理 
def remember(uid: str, user_msg: str, bot_payload: dict):
    s = CONVERSATIONS[uid]
    if "history" not in s or not isinstance(s["history"], deque):
        s["history"] = deque(list(s.get("history", [])), maxlen=20)

    s["history"].append({"role": "user", "content": user_msg[:200]})
    assistant_memory = {"role": "assistant", "content": bot_payload.get("answer", "")}
    if "source" in bot_payload:
        assistant_memory["source"] = bot_payload.get("source")
    s["history"].append(assistant_memory)
# ----------- run_llm_stream -----------
def run_llm_stream(prompt: str, model_name: str, max_new_tokens: int = 4096, temperature: float = 0.1):
    """
    重構後的串流生成：直接呼叫 vLLM Docker API
    """
    client, target_model_name = get_llm_client(model_name)
    
    logger.info(f"[LLM] 呼叫模型: {target_model_name} (User選: {model_name})")

    try:
        messages = [{"role": "user", "content": prompt}]

        response = client.chat.completions.create(
            model=target_model_name,
            messages=messages,
            max_tokens=max_new_tokens,
            temperature=temperature,
            stream=True,  # 開啟串流模式
            extra_body={
                "repetition_penalty": 1.05, # 防止跳針
                "stop_token_ids": [151643, 151645] # Qwen 的結束符號
            }
        )

        # 逐字回傳 (Yield)
        for chunk in response:
            if chunk.choices[0].delta.content:
                yield chunk.choices[0].delta.content

    except Exception as e:
        logger.error(f"LLM API 連線失敗: {e}", exc_info=True)
        yield f"⚠️ 模型服務連線錯誤: {str(e)}\n請確認 Docker 是否已啟動。"

def run_llm(prompt: str, model_name: str, *, max_new_tokens: int = 128, temperature: float = 0.1, use_cache: bool = True) -> str:

    if use_cache:
        cache_key = get_cache_key(prompt, model_name, max_new_tokens, temperature)
        if cache_key in PATTERN_CACHE:
            return PATTERN_CACHE[cache_key]

    full_response = "".join(run_llm_stream(prompt, model_name, max_new_tokens, temperature))
    
    if use_cache and len(PATTERN_CACHE) < CACHE_MAX_SIZE:
        PATTERN_CACHE[cache_key] = full_response
        
    return full_response

def extract_json(txt: str) -> dict | None: 
    """優化的 JSON 擷取函數""" 
    txt = txt.strip() 
    # 嘗試直接解析 
    try: 
        return json.loads(txt) 
    except json.JSONDecodeError: 
        pass 
    # 尋找 JSON 區塊 
    try: 
        start_index = txt.find('{')
        if start_index == -1:
            return None 
        
        level = 0 
        for i in range(start_index, len(txt)): 
            char = txt[i] 
            if char == '{':
                level += 1 
            elif char == '}':
                level -= 1
                if level == 0:
                    json_str = txt[start_index:i + 1]
                    try: 
                        return json.loads(json_str) 
                    except json.JSONDecodeError: 
                        continue 
        return None 
    except Exception as e:
        logger.error("extract_json 錯誤: %s", e)
        return None

# ---------- 4. 智能路由系統 ---------- #
def smart_router(user_q: str, model_name: str, hist: list[dict], mode: str, complexity_info: dict | None = None, has_data_in_memory: bool = False) -> dict:
    """
    智能路由系統
    """

    ROUTER_CONFIG = {
        "da": {
            "analysis_with_chart": """
            - **定義**：使用者在「同一個指令」中，同時明確要求「分析/解讀/洞察」以及「畫圖/視覺化/圖表」。
            - **關鍵字**：「分析並畫圖」、「趨勢圖」、「視覺化」。
            - **優先級**：最高。""",
            
            "generate_chart": """
            - **定義**：使用者的指令非常聚焦在「產出圖片」，沒有要求深入的文字報告。
            - **關鍵字**：「畫一張散點圖」、「繪製折線圖」。""",
            
            "report_analysis": """
            - **前置條件**：`is_company_report: true`。
            - **定義**：針對「公司內部產能報表」進行標準化的解讀與指標計算。""",
            
            "general_chat": """
            - **定義**：針對分析結果的討論。"""
        },
        
        "db": {
            "generate_sql": """
            - **定義**：使用者明確要求「生成 SQL 語法」供複製使用，而非直接查詢結果。
            - **特徵**：包含「給我不包含執行的 SQL」、「寫一段 SQL code」、「生成 Query 語句」。
            - **目標**：產出 Markdown 格式的 SQL 代碼塊。""",
            
            "database_query": """
            - **定義**：使用者在尋找或計算「資料內容」本身（如彙總、篩選、排行、TopN）。
            - **特徵**：問題重點在數值/列集的取得，Agent 需要執行 SQL 並回傳結果。""",
            
            "metadata_query": """
            - **定義**：使用者在理解「結構/字典」資訊（如：有哪些 table、欄位意義）。""",
            
            "general_chat": """- **定義**：對查詢結果的追問或討。"""
        },
        
        "erp": {
            "erp_query": """- **定義**：取得一份 ERP 報表。""",
            "erp_analysis": """- **定義**：對剛獲取的 ERP 報表進行分析。""",
            "general_chat": """- **定義**：對 ERP 查詢或 ERP 分析的結果討論或追問。""",
        },
        
        "chat": {
            "company_info": """
            - **定義**：涉及「本公司」、「內部流程」、「分機」、「代碼」的問題。""",
            "translation": """- **定義**：純語言翻譯。""",
            "general_chat": """- **定義**：通用對話，與公司無關的技術支援或閒聊。""",
            "rag_erp": """
            - **定義**：處理「模糊需求」或「詢問方法」的場景。
            - **適用情境**：
                1. 使用者不知道要查哪張表 (e.g., "今日產能去哪看？"）。
                2. 使用者詢問數據定義或來源，且可能需要數據驗證 (e.g., "那裡面有數字嗎？")。
                3. 使用者對系統操作流程的提問。
            - **行為**：先檢索知識庫，若發現可執行的報表，會自動執行並回傳數據；若無，則回傳說明。
            """
        }
    }

    def get_prompt_text_for_mode(mode: str) -> str:
        """
        將 Config 動態轉換為 LLM 閱讀的 Prompt String
        """
        actions = ROUTER_CONFIG.get(mode, ROUTER_CONFIG["chat"])
        prompt_lines = []
        for idx, (action, desc) in enumerate(actions.items(), 1):
            clean_desc = desc.strip()
            prompt_lines.append(f"{idx}. **`{action}`**\n{clean_desc}")
        return "\n\n".join(prompt_lines)


    current_mode_config = ROUTER_CONFIG.get(mode, ROUTER_CONFIG["chat"])
    parts = user_q.strip().split(maxsplit=1)

    if parts:
        potential_action = parts[0]
        if potential_action in current_mode_config:
            real_q = parts[1] if len(parts) > 1 else ""

            logger.info(f"[router] Fast Path Hit: mode={mode}, action={potential_action}, real_q={real_q}")
            return {
                "action": potential_action,
                "mode": mode,
                "reasoning": "User explicit override (Fast Path)",
                "cleaned_user_q": real_q
            }

    hist_txt = history_block(hist)
    intent_defs_text = get_prompt_text_for_mode(mode)
    context_hint = []

    if complexity_info:
        context_hint.append(f"[complexity] {json.dumps(complexity_info, ensure_ascii=False)}")
    if has_data_in_memory:
        context_hint.append("[memory] has_data_in_memory=True")

    ctx = "\n".join(context_hint)

    prompt = f"""
    # 角色
    你是一個企業 AI 助理的意圖路由器。請根據定義判斷意圖。

    **模式**: 
    {mode}
    
    **意圖定義**: 
    {intent_defs_text}
    
    **對話歷史**:
    {hist_txt}
    
    **上下文**: 
    {ctx}
    
    **用戶問題**: 
    "{user_q}"

    # 輸出格式 (JSON)
    {{ "reasoning": "...", "intent": "..." }}
    """

    try:
        llm_response_str = run_llm(prompt, model_name, max_new_tokens=128, temperature=0.0)
        llm_json = extract_json(llm_response_str)
    except Exception as e:
        logger.error(f"[router] LLM Error: {e}")
        llm_json = None

    action = (llm_json or {}).get("intent")
    # 如果 LLM 回傳了不存在的 action (幻覺)，強制歸類為 general_chat
    if action not in current_mode_config:
        action = "general_chat"

    payload = llm_json or {}
    payload["action"] = action
    payload["mode"] = mode
    payload["cleaned_user_q"] = user_q.replace(action, "").strip()
    
    return payload

# ---------- 5. 優化的處理函數 ---------- #
def determine_complexity(df: pd.DataFrame) -> dict:
    """用來判斷在資料分析模式中，使用者上傳的資料是否為公司內部產能報表"""
    """
    determine data's complexity and type
    return a dict
    {
        "is_company_report": bool,
        "needs_preprocessing": bool,
        "confidence": float,
        "indicators_found": list
    }
    """
    pass

def handle_company_info(user_q: str, model_name: str) -> Generator[str, None, None]:
    """
    1. extract keywords from user question (user_q)
    2. retrieve relevant knowledge snippets from COMPANY_QA
    3. generate answer based on retrieved snippets and user question
    4. yield the answer in a streaming manner
    5. if the answer contains <SEND_FILE:xxx> tags, extract them and yield file download info
    6. finally, yield the clean answer without file tags
    """
    questions = COMPANY_QA["Q"].astype(str)
    answers = COMPANY_QA["A"].astype(str)
    knowledge_list = (questions + "\n" + answers).tolist() if not COMPANY_QA.empty else []
    hist = history_block(CONVERSATIONS["global"]["history"])

    keyword_prompt = f"""
    你是一個「企業知識檢索」專家，負責為 RAG 系統產生最佳搜尋關鍵字。

    【你的任務】
    請從【用戶問題】中，精準擷取 **1~3 個最關鍵、最能代表查詢意圖的詞彙**。
    這些詞彙將用來比對公司資料庫條目，因此務必要「具體」、「可用於搜尋」、「能縮小主題範圍」。

    【規則】
    1. 分析關聯性：判斷**用戶當前問題**是否為**對話歷史**的延續，若是，請根據歷史內容調整關鍵字選擇，以確保關鍵字能涵蓋整體對話脈絡。
    2. 禁用停用詞：不得輸出如「我、你、我們、是否、可以、怎麼、如何、需要、知道、的、嗎、請、一下」等語助詞或功能詞。
    3. 每一個關鍵字應該只代表「一個概念」，不要把多個概念黏在一起。
    - 例如：「週六 想加班 要怎麼申請？」 → 關鍵字應該是 ["週六", "加班", "申請"]，而不是 ["週六加班申請"]。
    4. 對中文問題而言，每個關鍵字通常應在 2~4 個字以內；若一句話裡有多個名詞，請拆成多個關鍵字。
    5. 採用名詞或高資訊內容詞，例如：表單名稱、系統代碼、部門名稱、作業名稱、重要名詞等。
    6. 若用戶問題中有多個主題，請選出對回答最重要的核心概念。
    7. 僅能輸出「純 JSON」，不得加入說明文字。

    【用戶當前問題】
    "{user_q}"

    【對話歷史】
    "{hist}"

    【JSON 格式】
    {{"keywords": ["關鍵字1", "關鍵字2"]}}
    """
    keyword_str = run_llm(keyword_prompt, model_name, max_new_tokens=64, temperature=0.0, use_cache=False)
    keyword_json = extract_json(keyword_str)
    keywords = keyword_json.get("keywords", [])
    logger.info(f"RAG Keywords: {keywords}")

    relevant_snippets = []
    for keyword in keywords:
        if not keyword: continue
        for snippet in knowledge_list:
            if keyword in snippet and snippet not in relevant_snippets:
                relevant_snippets.append(snippet)

    logger.info(f"[RAG] Matched snippets: {len(relevant_snippets)}")

    if not relevant_snippets:
        msg = f"目前在公司知識庫中，找不到和「{user_q}」明確相關的資料，因此無法提供精準的說明。若有需要，建議向相關主管或人事單位確認最新規範。"
        chunk_size = 64
        for i in range(0, len(msg), chunk_size):
            yield msg[i:i + chunk_size]
        return

    total_text = "\n".join(relevant_snippets)
    total_len = len(total_text)
    final_context_for_llm = ""
    batch_size = 20000

    if total_len > batch_size:
        logger.info("Start to batch summarization")
        chunks = [total_text[i: i + batch_size] for i in range(0, total_len, batch_size)]
        summarized_points: List[str] = []
        yield json.dumps(
            {
                "type": "progress",
                "content": f"資料量較大，正在分批閱讀 {len(chunks)} 份文件...",
            },
            ensure_ascii=False,
        ) + "\n"

        for i, chunk in enumerate(chunks):
            yield json.dumps(
                {
                    "type": "progress",
                    "content": f"正在分析第 {i + 1}/{len(chunks)} 部分...",
                },
                ensure_ascii=False,
            ) + "\n"

            extract_prompt = f"""
            請閱讀以下片段，並「只」提取與用戶問題「{user_q}」明確相關的重點資訊。
            如果片段中沒有任何與問題相關的資訊，請只回覆「無相關資訊」。

            請直接列點，不要廢話，也不要重複原文大段內容。

            【片段內容】
            {chunk}
            """
            # logger.info(f"{chunk}")

            extracted_info_stripped = run_llm(extract_prompt, model_name, max_new_tokens=512, temperature=0.0) or ""
            logger.info(f"[RAG] chunk {i+1} extracted: {extracted_info_stripped}")
            if not extracted_info_stripped:
                continue
            if extracted_info_stripped in ("無", "无", "無相關資訊", "无相关资讯", "沒有相關資訊", "沒有相關資料"):
                continue
            if len(extracted_info_stripped) <= 5:
                continue
            
            summarized_points.append(extracted_info_stripped)

        final_context_for_llm = "\n".join(summarized_points).strip()
        if not final_context_for_llm:
            logger.warning("[RAG] Summarization result is empty, fallback to original snippets")
            final_context_for_llm = total_text
        
        logger.info(f"[RAG] 分批閱讀完成，context 字數: {len(final_context_for_llm)}")
        yield json.dumps(
            {"type": "progress", "content": "分析完成，正在生成回答..."},
            ensure_ascii=False,
        ) + "\n"

    else:
        final_context_for_llm = total_text

    prompt = f"""【
    AI 任務指令】
    針對【用戶問題】，請根據下方的【已知資訊】整理出能解決【用戶問題】的答案並提供給用戶**專業且詳盡**的回答。

    【已知資訊】
    {final_context_for_llm}

    【用戶問題】
    "{user_q}"

    【回答排版要求 (務必遵守)】
    1. **語氣**：請用專業但親切的口吻。
    2. **結論格式**：請自行決定是否要生成結論。
    3. **檔案處理**：
    - 若【已知資訊】中有明確提到相關檔案（如申請表、說明書），請在適當位置插入 `<SEND_FILE:檔案全名>` 標籤。
    - **禁止在回答文字中提到「請參考附件」等語句**。
    4. **排版輸出 (Markdown)**
    - **標題：** 使用 `#####` 區分不同分析段落，例如:
    - `##### SF120R 產能概況`
    - `##### SF122R 投入人力分析`
    - `##### 綜合比較與結論`
    - **重點：** 關鍵發現請用**粗體**標示。
    - **表格：** 若數據量適中，請將 JSON 中的 List 轉換為 Markdown 表格以便閱讀。

            # 📌 表格輸出硬性規則（必須遵守，否則表格會錯誤）

            1. **前後空行**：表格的「正上方」與「正下方」必須強制各留一行空行，否則無法顯示。
            2. **標準語法**：必須使用標準 Markdown 分隔線語法 `|---|`。
            3. **格式範例（請直接模仿此結構）：**

                (這是前一段文字)
               
               | 欄位 A | 欄位 B | 欄位 C |
               | :--- | :--- | :--- |
               | 數據 1 | 數據 2 | 數據 3 |
               | 數據 4 | 數據 5 | 數據 6 |

               (這是後一段文字)

            🔥 禁止將表格標題（如「產能比較表」）放入表格的第一列中，標題請寫在表格上方。
            🔥 禁止省略第二列的分隔線（即 `|---|` 這一行絕對不能少）。

            具體規則： 
            - 正確區分標頭與表格文字，標頭就標頭、表格文字就表格文字。
            - 表格**前後各留一空行**。 
            - **第一行一定是表頭**，第二行一定是 | --- | --- | --- | 這種分隔線。 
            - 不要在表格行裡再加額外說明文字（例如整段評論），評論請寫在表格**下方的段落**。 
            - 若要加 emoji，建議只放在表格外面的文字敘述，不要放在表頭或分隔線那行。 

    【重要回答限制（務必遵守）】
    1. 回答內容「僅能」根據【已知資訊】中「明確描述的事實」進行整理，不得補充未被描述的設計理念、系統初衷、或推測性原因。
    2. 若【已知資訊】中未說明「為什麼」系統如此設計，請僅描述「目前行為或呈現結果」，不得自行解釋原因。
    3. 禁止使用以下語意或其變形：
    - 「設計初衷」
    - 「為了提升效率」
    - 「刻意規劃」
    - 「系統考量」
    - 「因此可以推斷」
    4. 若問題涉及「是否具備某功能」，而【已知資訊】未明確描述，請以「文件未描述此行為」作為回答方式。
    5. 回答風格需符合「系統規格說明 / 稽核說明」等級，而非教育或說明性文章。
    6. 鞋子的單位是「雙」


    請開始你的回答：
    """
    
    full_answer_chunks: List[str] = []
    for token in run_llm_stream(prompt, model_name, max_new_tokens=4096, temperature=0.3): 
        full_answer_chunks.append(token)
    
    full_answer = "".join(full_answer_chunks)
    file_tags = re.findall(r'<SEND_FILE:([^>]+)>', full_answer)
    clean_answer = re.sub(r'<SEND_FILE:[^>]+>', '', full_answer).strip()

    if not any(kw in user_q for kw in ["加班", "補休", "申請表", "overtime"]):
        filtered_tags = []
        for t in file_tags:
            if t.lower().startswith("overtime"):
                logger.warning(f"[RAG] 移除和問題無關的檔案標籤: {t}")
                continue
            filtered_tags.append(t)
        file_tags = filtered_tags

    if clean_answer:
        chunk_size = 64
        for i in range(0, len(clean_answer), chunk_size):
            yield clean_answer[i: i+chunk_size]
    else:
        yield "（詳見下方檔案）\n"

    if file_tags:
        logger.info(f"偵測到檔案標籤: {file_tags}")
        seen_files = set()

        for file_key in file_tags:
            file_key = file_key.strip()
            if not file_key or file_key in seen_files:
                continue
            seen_files.add(file_key)

            if file_key not in FILES_REGISTRY:
                logger.warning(f"未知的檔案 Key: {file_key} (不在 FILES_REGISTRY 中)")
                continue

            file_info = FILES_REGISTRY[file_key]
            matched_path = file_info["path"]
            display_name = file_info["display"]
            mime_type = file_info["mimetype"]
            preview = file_info.get("preview", False)

            if not matched_path.exists():
                logger.warning(f"檔案路徑不存在: {matched_path}")
                continue

            try:
                with open(matched_path, "rb") as f:
                    b64 = base64.b64encode(f.read()).decode("UTF-8")

                if preview and mime_type == "application/pdf":
                    preview_event = {
                        "type": "pdf_preview",
                        "filename": display_name,
                        "content_b64": b64,
                    }

                    yield "\n" + json.dumps(preview_event, ensure_ascii=False) + "\n"
                    logger.info(f"已發送 PDF 預覽事件: {display_name}")
                
                else:
                    download_event = {
                        "type": "file_download",
                        "filename": display_name,
                        "content_b64": b64,
                    }

                    yield "\n" + json.dumps(download_event, ensure_ascii=False) + "\n"
                    logger.info(f"已發送檔案下載事件: {display_name}")

            except Exception as e:
                logger.error(f"讀取檔案失敗 {matched_path}: {e}", exc_info=True)

def rag_erp(user_q: str, session_state: dict, erp_query_func: Callable, model_name: str, accumulated_text: list) -> Generator[str, None, None]:

    yield json.dumps({"type": "progress", "content": "正在檢索知識庫與分析需求...\n"}, ensure_ascii=False) + "\n"

    rag_context = ""
    try:
        for chunk in handle_company_info(user_q, model_name):
            if isinstance(chunk, str) and not chunk.startswith("{") and not chunk.startswith("METADATA"):
                rag_context += chunk

    except Exception as e:
        logger.error(f"RAG 檢索失敗: {e}")
        rag_context = ""

    decision_prompt = f"""
    # 任務
    你是一個問題解決專家。請閱讀下方的【檢索資訊】，並判斷**採取什麼行動**最能直接解決【使用者問題】。

    【檢索資訊 (Context)】
    {rag_context}

    【使用者問題】
    "{user_q}"

    # 判斷邏輯
    請分析【檢索資訊】中的操作建議：
    1. **EXECUTE (執行)**：
       - 如果資訊明確指出某個報表含有使用者需要的數據。
       - 即使使用者只是問「有沒有數字」，也請視為「執行查詢」以提供證據。
       - 請提取該報表代號，並將問題改寫為明確的查詢指令。
    
    2. **REPLY_ONLY (純回應)**：
       - 如果資訊只是一般定義、流程說明，或者沒有提到具體可執行的報表。

    # 輸出格式 (JSON Only)
    {{
        "action": "EXECUTE" 或 "REPLY_ONLY",
        "target_report": "<report_name>" (若無則 null),
        "refined_query": "查詢 report_name 今日的產能數據" (給 API 用的指令),
        "reason": "知識庫指出 report_name 可讀取產能，故執行此報表。"
    }}
    """

    try:
        decision_str = run_llm(decision_prompt, model_name=model_name, max_new_tokens=256, temperature=0.0)
        decision = extract_json(decision_str) or {"action": "REPLY_ONLY"}
    except Exception as e:
        logger.error(f"Decision Logic Error: {e}")
        decision = {"action": "REPLY_ONLY"}

    if decision.get("action") == "EXECUTE":
        target = decision.get("target_report")
        refined_q = decision.get("refined_query")
        yield json.dumps({"type": "progress", "content": f"根據知識庫指引，解答位於 **{target}**，正在執行查詢...\n"}, ensure_ascii=False) + "\n"
    
        yield from erp_query_func(
            user_q=refined_q, 
            session_state=session_state, 
            run_llm_func=run_llm,
            run_llm_stream_func=run_llm_stream, 
            model_name=model_name, 
            accumulated_text=accumulated_text,
            ERP_QUERY=ERP_QUERY,
            erp_session_lock=erp_session_lock,
            initialize_erp_session=lambda: initialize_erp_session(session_state)
        )

    else:
        yield rag_context
        accumulated_text.append(rag_context)

# ---------- 6. Flask Routes ---------- #
@app.route("/feedback", methods=["POST"])
def feedback():
    """
    接收並處理來自前端的使用者回饋。
    """
    # 1. 從請求中獲取 JSON 資料
    data = request.get_json()
    if not data:
        logger.error("Feedback endpoint received a request without JSON data.")
        return jsonify({"error": "Invalid request"}), 400

    interaction_id = data.get("interaction_id")
    uid = data.get("uid")
    mode = data.get("mode")
    point = data.get("point")
    feedback = data.get("fb_or_info", "").strip()
    feedback_with_history = data.get("feedback_with_history")

    try:
        update_sql = sql_text("""
            UPDATE agent 
            SET point = :point, 
                feedback = :feedback,
                feedback_with_history = :feedback_with_history
            WHERE id = :interaction_id;
        """)

        with log_db_engine.connect() as conn:
            result = conn.execute(update_sql, {
                "point": point,
                "feedback": feedback,
                "feedback_with_history": feedback_with_history,
                "interaction_id": interaction_id
            })
            conn.commit()

            if result.rowcount > 0:
                logger.info(f"[feedback] - DB updated successfully for ID: {interaction_id}")
            else:
                logger.warning(f"[feedback] - Interaction ID {interaction_id} not found in DB, update skipped.")

    except Exception as e:
        logger.error(f"[feedback] - DB Update Error: {e}")

    if uid and mode and feedback:
        try:
            session = CONVERSATIONS[uid][mode]
            system_msg_content = ""

            if point is None:
                system_msg_content = f"[用戶補充資訊] 用戶補充說明：『{feedback}』。請將此資訊納入對話脈絡。"

            elif point < 0:
                system_msg_content = f"[系統修正] 用戶對上一則回答不滿意並指正：『{feedback}』。請務必修正此錯誤。"

            else:
                system_msg_content = f"[用戶回饋] 用戶表示：『{feedback}』。"
 
            if system_msg_content:
                session["history"].append({"role": "system", "content": system_msg_content})
                logger.info(f"Memory injected for {uid}: {system_msg_content}")

        except Exception as e:
            logger.error(f"Memory Injection Error: {e}")

    return jsonify({"status": "ok"}), 200

@app.route("/health", methods=["GET"])
def health():

    return jsonify({
        "status": "ok",
        "ip": request.remote_addr,
    }), 200

@app.route("/file_event", methods=['POST'])
def file_event():
    try:
        data = request.get_json(force=True) or {}
        uid = request.headers.get("X-Real-IP", request.remote_addr)
        def process_file_event():
            try:
                added = data.get("added", [])
                removed = data.get("removed", [])
                current_list = data.get("current_list", [])
                
                if added:
                    logger.info(f"已上傳{added}，已上傳 {len(current_list)} 份檔案")
                if removed:
                    logger.info(f"已移除{removed}")
                
                CONVERSATIONS[uid]["uploaded_filenames"] = current_list

            except Exception as e:
                logger.error(f"處理檔案事件時發生錯誤: {e}")
        
        executor.submit(process_file_event)
        return jsonify({"ok": True}), 200
        
    except Exception as e:
        logger.error(f"/file_event 發生錯誤: {e}")
        return jsonify({"ok": False, "error": str(e)}), 400
    
@app.route("/agent", methods=["POST"])
def agent():
    start_time = time.time()
    current_ip = request.json.get("user_ip") or request.remote_addr
    
    request_data = {
        "uid": request.json.get("uid"),
        "user_ip": current_ip,
        "question": request.json.get("question"),
        "mode": request.json.get("mode"),
        "model_name": request.json.get("model_name", "Qwen3-30B-Instruct"),
        "history": request.json.get("history", []),
        "uploaded_file_content": request.json.get("uploaded_file_content"),
        "uploaded_file_json_data": request.json.get("uploaded_file_json_data", []),
        "uploaded_filenames": request.json.get("uploaded_filenames", [])
    }

    uid = request_data["uid"]
    user_q = request_data["question"].strip()
    mode = request_data["mode"]
    model_name = request_data.get("model_name")
    frontend_history = request_data.get("history", [])

    logger.info(f"[Agent] 處理問題 [{uid}]: mode: {mode} - {user_q}")
    session = CONVERSATIONS[uid][mode]
    
    def generate_stream():
        """串流生成器 - 不再直接訪問 request 物件"""
        global ERP_SESSION
        accumulated_text = []
        action = "unknown"
        interaction_id = None
        is_disconnected = False
        df = None

        try:
            uploaded_file_json_data = request_data["uploaded_file_json_data"]
            complexity_info = None

            if uploaded_file_json_data:
                try:
                    df = pd.DataFrame(uploaded_file_json_data)
                    session["last_dataframe"] = df
                    complexity_info = determine_complexity(df)
                    session["last_complexity_info"] = complexity_info

                    logger.info(
                    f"[complexity] 分析完成 - "
                    f"is_report: {complexity_info.get('is_company_report')}, "
                    f"confidence: {complexity_info.get('confidence', 0):.2f}, "
                    f"indicators: {complexity_info.get('indicators_found', [])}"
                    )
                except Exception as e:
                    logger.error(f"複雜度分析失敗: {e}", exc_info=True)

            else:
                df = session.get("last_dataframe")
                complexity_info = session.get("last_complexity_info")

            if not session["history"] and frontend_history:
                for h in frontend_history:
                    session["history"].append(h)

            backend_history = list(session["history"])

            route = smart_router(user_q=user_q, 
                                model_name=model_name, 
                                hist=backend_history, 
                                mode=mode, 
                                complexity_info=complexity_info,
                                has_data_in_memory=("last_api_data" in session)
                                )
            
            action = route["action"]
            real_q = route["cleaned_user_q"]

            global SECRET_INFO
            # 記錄到資料庫
            logger.info(f"[generate_stream] IP: {current_ip}, question - {real_q}, action - {action}")

            try:
                with log_db_engine.connect() as conn:
                    result = conn.execute(
                        sql_text("INSERT INTO agent(mode, ask, ip, model_name, create_time) OUTPUT INSERTED.id VALUES (:mode, :ask, :ip, :model_name, GETDATE());"),
                        {"mode": mode, "ask": user_q, "ip": current_ip, "model_name": model_name}
                    )
                    interaction_id = result.scalar_one()
                    conn.commit()

            except Exception as e:
                logger.exception(f"寫入初始日誌失敗: {e}")

            initial_metadata = {"interaction_id": interaction_id, 
                                "status": "started",
                                "action": action, 
                                "mode": mode,
                                "uid": uid}
            
            yield "METADATA: " + json.dumps(initial_metadata, ensure_ascii=False) + "\n"

            if mode == "chat":
                if action == "general_chat":
                    chat_prompt = f"""
                        # Role (角色設定)
                        你現在是本公司的專屬 AI 助理。
                        你的個性親切、積極、有禮貌，且對公司事務有非常專業的了解。

                        # Dialogue History (近期對話)
                        {history_block(backend_history)}

                        # User Question (用戶當前問題)
                        {real_q}

                        # Guidelines (回答準則)
                        1. **語氣**：請用繁體中文回答，口吻要像一位專業的資深同事或秘書，不要過度生硬（避免使用「作為一個人工智能...」這類起手式）。
                        2. **範圍**：
                        - 如果是用戶閒聊（如問候、天氣），請輕鬆自然地回應。
                        3. **格式**：直接回答內容即可。

                        請開始回答：
                        """
        
                    for token in run_llm_stream(chat_prompt, model_name, max_new_tokens=4096, temperature=0.3):
                        yield token
                        accumulated_text.append(token)
            
                elif action == "translation":
                    for chunk in translation(user_q=user_q, model_name=model_name, run_llm_func=run_llm, run_llm_stream_func=run_llm_stream, extract_json_func=extract_json):
                        yield chunk
                        accumulated_text.append(chunk)

                elif action == "company_info":
                    for chunk in handle_company_info(user_q=real_q, model_name=model_name):
                        if chunk.startswith("{"):
                            yield chunk
                        else:
                            yield chunk
                            accumulated_text.append(chunk)
                
                elif action == "rag_erp":
                    yield from rag_erp(
                        user_q=real_q,
                        session_state=session,
                        erp_query_func=erp_query, 
                        model_name=model_name,
                        accumulated_text=accumulated_text
                    )

            elif mode == "da":

                # if action == "general_analysis":
                #     session["last_dataframe"] = df
                #     data_info = generate_general_data_info(df)
                #     session["last_data_info"] = data_info
                #     session["last_action_context"] = {"action": "general_analysis"}

                #     for chunk in general_analysis_stream(real_q, df, model_name, session, run_llm_stream, GENERAL_ANALYSIS_STREAM):
                        
                #         if isinstance(chunk, dict):
                #             chunk_type = chunk.get("type")
                #             content = chunk.get("content", "")

                #             if chunk_type == "text":
                #                 yield content
                #                 accumulated_text.append(content)
                            
                #             elif chunk_type == "error":
                #                 yield f"錯誤: {content}"
                #                 accumulated_text.append(f"錯誤: {content}")

                #             else:
                #                 yield json.dumps(chunk, ensure_ascii=False) + "\n"

                #         else:
                #             yield chunk
                #             accumulated_text.append(chunk)

                if action == "report_analysis":
                    for chunk in report_analysis_stream(real_q, df, model_name, session, run_llm_stream, REPORT_ANALYSIS_STREAM):
                        if isinstance(chunk, dict):
                            chunk_type = chunk.get("type")
                            content = chunk.get("content", "")
                            
                            if chunk_type == "text":
                                yield content
                                accumulated_text.append(content)

                            elif chunk_type == "error":
                                yield f"錯誤: {content}"
                                accumulated_text.append(f"錯誤: {content}")
                            
                        else:
                            yield chunk
                            accumulated_text.append(chunk)

                elif action == "generate_chart":
                    yield from generate_chart(real_q, model_name, session, mode, generate_report_data_info, generate_general_data_info, GENERATE_CHART, run_llm_stream, uploaded_file_json_data=request_data.get("uploaded_file_json_data"))

                elif action == "analysis_with_chart":
                    yield from generate_chart(real_q, model_name, session, mode, generate_report_data_info, generate_general_data_info, GENERATE_CHART, run_llm_stream, uploaded_file_json_data=request_data.get("uploaded_file_json_data"))

                    session["last_dataframe"] = df
                    data_info = generate_general_data_info(df)
                    session["last_data_info"] = data_info
                    session["last_action_context"] = {"action": "general_analysis", "offered_chart": True}
                    for chunk in general_analysis_stream(real_q, df, model_name, session, run_llm_stream, GENERAL_ANALYSIS_STREAM):

                        if isinstance(chunk, dict):
                            chunk_type = chunk.get("type")
                            content = chunk.get("content", "")

                            if chunk_type == "text":
                                yield content
                                accumulated_text.append(content)

                            elif chunk_type == "error":
                                yield f"錯誤: {content}"
                                accumulated_text.append(f"錯誤: {content}")
                        else:
                            yield chunk
                            accumulated_text.append(chunk)
                        
            elif mode == "db":
                
                all_schema_paths = {
                    **db1_SCHEMA_PATHS,
                    **db2_SCHEMA_PATHS,
                    **db3_SCHEMA_PATHS
                }
                total_schemas = get_loaded_schemas(all_schema_paths)
                
                yield from db_process.db_process_stream(
                    user_q=real_q,
                    action=action,
                    model_name=model_name,
                    run_llm_func=run_llm,
                    extract_json_func=extract_json,
                    run_llm_stream_func=run_llm_stream,
                    ENGINES=ENGINES,
                    schemas=total_schemas, 
                    require_safety=True,
                    syntax_examples=SYNTAX_EXAMPLES,
                    accumulated_text=accumulated_text
                )   

                yield chunk

            elif mode == "erp":

                if action == "erp_query":

                    yield from erp_query(
                        user_q=real_q, 
                        session_state=session, 
                        run_llm_func=run_llm,
                        run_llm_stream_func=run_llm_stream, 
                        model_name=model_name, 
                        accumulated_text=accumulated_text, 
                        ERP_QUERY=ERP_QUERY,
                        erp_session_lock=erp_session_lock,
                        initialize_erp_session=lambda: initialize_erp_session(session)
                    )

                elif action == "erp_analysis":
                    yield from erp_analysis(
                        user_q=real_q, 
                        session_state=session,
                        run_llm_func=run_llm,
                        run_llm_stream_func=run_llm_stream, 
                        model_name=model_name, 
                        accumulated_text=accumulated_text, 
                        ERP_ANALYSIS=ERP_ANALYSIS,
                        erp_session_lock=erp_session_lock,
                        initialize_erp_session=lambda: initialize_erp_session(session)
                    )
                

                elif action == "general_chat":
                    # 處理追問
                    report_name = session.get("last_report_name")
                    ctx = session.get("last_report_data")
                    ctx = json.dumps(ctx, ensure_ascii=False)
                    if ctx:
                        follow_up_prompt = f"""
                            你是 ERP 報表助理。
                            使用者正在針對報表 **{report_name}** 進行追問或閒聊。
                            
                            [報表數據片段]
                            {ctx}

                            [使用者追問]
                            {real_q}
                            
                            請根據數據片段回答使用者的問題。如果問題與數據無關，請正常回答即可。
                        """
                        for token in run_llm_stream(follow_up_prompt, model_name, max_new_tokens=2048, temperature=0.2):
                            yield token
                            accumulated_text.append(token)

                    else:
                        fallback_prompt = f"""
                        你是本公司的 ERP 報表助理。
                        目前沒有已載入的報表資料。
                        
                        使用者問題：{real_q}
                        
                        請親切地回答。如果使用者是想查詢報表，請引導他們提供報表代號。
                        """
                        for token in run_llm_stream(fallback_prompt, model_name, max_new_tokens=1024, temperature=0.3):
                            yield token
                            accumulated_text.append(token)


        except GeneratorExit:
            logger.info(f"[{uid}] Client disconnected (Stream stopped).")
            is_disconnected = True
            return
        
        except Exception as e:
            logger.error(f"串流處理錯誤: {e}", exc_info=True)
            error_msg = f"處理時發生錯誤: {str(e)}"
            if not is_disconnected:
                yield error_msg
            accumulated_text.append(error_msg)

        finally:
            if not is_disconnected:
                duration = round(time.time() - start_time, 3)
                final_metadata = {
                    'interaction_id': interaction_id,
                    'status': 'completed',
                    'duration': duration,
                    'action': action,
                    "uid": uid
                }

                if interaction_id:
                    final_answer = "".join(accumulated_text)
                    metadata_to_log = {
                        "route_action": action,
                        "duration": duration
                    }
                    executor.submit(
                        update_database_log,
                        interaction_id,
                        final_answer,
                        action,
                        metadata_to_log
                    )
            
                try:
                    yield "FINAL_METADATA: " + json.dumps(final_metadata, ensure_ascii=False) + "\n"

                except GeneratorExit:
                    pass

            remember(uid, user_q, {"answer": "".join(accumulated_text), "action": action})
    
    def generate_stream_encoded():
        try:
            for chunk in generate_stream():
                if isinstance(chunk, str):
                    yield chunk.encode("UTF-8")
                elif isinstance(chunk, bytes):
                    yield chunk
                else:
                    yield chunk.encode("UTF-8")
        except GeneratorExit:
            return
        
        except Exception as e:
            logger.error(f"Encoding stream error: {e}")
            return

    return Response(generate_stream_encoded(), mimetype='text/plain; charset=utf-8')
                                
@app.route("/production_counts", methods=["GET"])
def production_counts():
    
    date_str = request.args.get("date", "").strip()
    
    if not date_str:
        date_str = date.today().strftime("%Y-%m-%d")

    else:
        try:
            datetime.strptime(date_str, "%Y-%m-%d")
        except ValueError:
            return jsonify({"success": False, "error": "日期格式錯誤，請用 YYYY-MM-DD"}), 400
    
    pattern = f"{date_str}%"

    line_a = """
        SELECT COUNT(*)
        FROM image_recognition
        WHERE camera_no = 2 AND [Time] LIKE :pattern
    """

    line_b = """
        SELECT COUNT(*)
        FROM image_recognition
        WHERE camera_no = 4 AND [Time] LIKE :pattern
    """

    try:
        params = {"pattern": pattern}
        with log_db_engine.connect() as conn:
            line_a_count = conn.execute(sql_text(line_a), params).scalar_one()
            line_b_count = conn.execute(sql_text(line_b), params).scalar_one()
        
        return jsonify({
            "success": True,
            "date": date_str,
            "data": {
                "line_a": line_a_count,
                "line_b": line_b_count,
                "line_c": 0,
                "line_d": 0
            }
        }), 200
    
    except Exception as e:
        return jsonify({
            "success": False,
            "error": f"資料庫查詢失敗: {e}"
        }), 500

def update_database_log(interaction_id, answer, action, metadata):
    """資料庫更新"""
    try:
        with log_db_engine.connect() as conn:
            conn.execute(
                sql_text("""
                    UPDATE agent 
                    SET ans = :ans, action = :action, duration = :duration
                    WHERE id = :id
                """),
                {
                    "ans": answer,
                    "action": action,
                    "duration": metadata.get("duration", 0),
                    "id": interaction_id
                }
            )
            conn.commit()
    except Exception as e:
        logger.error(f"更新資料庫失敗: {e}")

# ---------- 9. 啟動設置 ---------- #
if __name__ == "__main__":

    logger.info("預載入預設模型...\n")
    logger.info("預設模型載入完成")
    port = int(os.getenv("PORT", "5001"))
    app.run(host="0.0.0.0", port=port, debug=True, threaded=True)
