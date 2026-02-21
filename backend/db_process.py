import re
import json
import logging
import pandas as pd
from sqlalchemy import text as sql_text
from typing import Dict, Any, Generator, List, Optional, Callable

logger = logging.getLogger("agent")


# 統一回傳格式
def yield_message(msg_type: str, content: str, accumulated_list: List = None, extra: Dict = None):
    if msg_type == "code":
        accumulated_list.append(f"\n```sql\n{content}\n```\n")
    elif msg_type == "text":
        accumulated_list.append(content)
    elif msg_type == "error":
        accumulated_list.append(f" [Error: {content}] ")

    payload = {"type": msg_type, "content": content}
    if extra:
        payload.update(extra)

    return json.dumps(payload, ensure_ascii=False) + "\n"

def clean_sql_markdown(res: str) -> str:
    match = re.search(r"```sql\s*(.*?)```", res, re.DOTALL | re.IGNORECASE)
    if match: 
        return match.group(1).strip()

    match = re.search(r"```\s*(.*?)```", res, re.DOTALL)
    if match:
        return match.group(1).strip()

    return res.strip().strip('`')

def generate_sql_query(user_q: str, model_name: str, run_llm_func: Callable, extract_json_func: Callable, schemas: Dict, syntax_examples: str, require_safety: bool = True) -> Dict[str, str]:

    schema_json_str = json.dumps(schemas, ensure_ascii=False, indent=2)

    if require_safety:
        safety_instruction = """
        # Safely Mode (安全模式)
        1. **僅允許生成 `SELECT` 查詢**。嚴禁 `UPDATE`, `DELETE`, `INSERT`, `DROP`, `ALTER`, `TRUNCATE`。
        2. Agent 需要執行此指令，請確保語法絕對安全。
        3. 若使用者要求修改資料，請在 reasoning 中說明無法執行，並回傳空 sql。
        """
    else:
        safety_instruction = """
        # Flexible Mode (生成模式)
        1. 請根據使用者需求生成對應的 SQL (包含 `UPDATE`, `INSERT`, `DELETE`, `CREATE` 等皆可)。
        2. 不需要限制唯讀，目標是提供正確的語法供開發者複製使用。
        3. 請確保語法正確並符合 T-SQL 標準。
        """
        
    prompt = f"""
    # 角色
    你是一位精通 MS SQL Server (T-SQL) 的資料庫專家。

    # 任務
    請將使用者的自然語言問題 `user_q` 轉換為 SQL 查詢語句。
    
    # 判斷是否需要執行 (Crucial Step)
    請分析使用者的意圖是「想要查詢實際資料」還是「想要詢問語法/範例」。
    - 如果使用者問：「怎麼計算平均值？」、「給我寫法」、「教我 SQL」，請生成**範例 SQL** (可用 Placeholder 如 YourTable)，並將 `should_execute` 設為 `false`。
    - 

    # 使用者問題
    {user_q}

    # 資料庫結構 (Database Schema)
    {schema_json_str}

    # 語法參考
    {syntax_examples}

    {safety_instruction}

    # 思考與輸出規範
    1. **Reasoning**: 思考查詢邏輯。如果是詢問語法，請說明這是語法範例。
    2. **Format**: 必須支援跨資料庫查詢，使用 `[DatabaseName].[dbo].[TableName]`。
    3. **Date Format**: 時間格式請優先使用 'YYYY-MM-DD'。
    4. **Top N**: 若是真實查詢且未指定數量，預設加上 `TOP 50` 防止資料量過大。
    5. **Output**: 請直接回傳 JSON。

    # 輸出 JSON 格式範例
    {{
        "reasoning": "使用者想知道如何計算平均，這是一個語法教學請求。",
        "sql": "SELECT AVG(column_name) FROM [DatabaseName].[dbo].[TableName];",
        "should_execute": false
    }}
    OR
    {{
        "reasoning": "使用者查詢 table_name 表格的前 10 筆資料。",
        "sql": "SELECT TOP 10 * FROM [database_name].[dbo].[table_name];",
        "should_execute": true
    }}
    """
    try:
        response = run_llm_func(prompt, model_name, max_new_tokens=1024, temperature=0.0)
        result = extract_json_func(response)
        
        if not result:
            sql_only = clean_sql_markdown(response)
            if sql_only.upper().startswith("SELECT") or not require_safety:
                return {"reasoning": "解析 JSON 失敗，嘗試直接提取 SQL", "sql": sql_only, "should_execute": False}
            else:
                raise ValueError("無法解析 LLM 回傳的 JSON")

        return result

    except Exception as e:
        logger.error(f"[generate_sql error]: {e}")
        return {"reasoning": f"生成失敗: {e}", "sql": ""}

def execute_sql(sql: str, db_engine) -> pd.DataFrame:
    if not sql: 
        return pd.DataFrame()
    
    try:
        df = pd.read_sql(sql, db_engine)
        return df
    
    except Exception as e:
        logger.error(f"SQL Execution Failed: {e}")
        return pd.DataFrame({"Error": [str(e)]})

def db_process_stream(user_q: str, action: str, model_name: str, run_llm_func: Callable, run_llm_stream_func: Callable, extract_json_func: Callable, ENGINES: Any, require_safety: bool, schemas: dict, syntax_examples: str, accumulated_text: List) -> Generator[str, None, None]:

    if action == "general_chat":
        prompt = f"""
        # 角色
        你是一位精通 MS SQL Server 的資料庫專家。

        # 使用者問題
        {user_q}

        # Guidelines
        1. 請用繁體中文回答。
        2. 請針對使用者的資料庫概念、語法問題進行解釋。
        3. 如果使用者要求寫 SQL，請提供語法範例即可，不要嘗試執行。
        4. 語氣專業且親切。
        """
        for chunk in run_llm_stream_func(prompt, model_name, max_new_tokens=2048, temperature=0.3):
            yield yield_message("text", chunk, accumulated_text)
        return

    elif action == "metadata_query":
        schema_json_str = json.dumps(schemas, ensure_ascii=False, indent=2)
        yield yield_message("text", "正在檢索資料庫定義...", accumulated_text)

        prompt = f"""
        你是一個資料庫管理員 (DBA)。使用者正在詢問關於資料庫結構的問題。
        請根據提供的 Schema 定義回答。

        # Schema 定義
        {schema_json_str}

        # 使用者問題
        {user_q}

        請清楚列出相關的資料表、欄位名稱及其用途說明。
        """

        for chunk in run_llm_stream_func(prompt, model_name, max_new_tokens=1024, temperature=0.0):
            yield yield_message("text", chunk, accumulated_text)  
        return

    elif action == "generate_sql":
        is_execution_mode = False

    elif action == "database_query":
        is_execution_mode = True

    else:
        is_execution_mode = False

    yield yield_message("progress", "正在分析需求並生成 SQL 指令...", accumulated_text)
    
    general_result = generate_sql_query(user_q, model_name, run_llm_func, extract_json_func, schemas, syntax_examples, require_safety=is_execution_mode)
    sql = general_result.get("sql", "").strip()
    reasoning = general_result.get("reasoning", "")
    should_execute = general_result.get("should_execute", False)

    if not sql:
        yield yield_message("error", f"無法生成 SQL 指令")
        return

    yield yield_message("code", sql, accumulated_text)

    if not is_execution_mode or not should_execute:
        return

    yield yield_message("progress", "正在執行查詢...")

    forbidden_keywords = r"(?i)\b(UPDATE|DELETE|INSERT|DROP|TRUNCATE|ALTER|CREATE)\b"
    if re.search(forbidden_keywords, sql):
        yield yield_message("error", "基於安全考量，系統拒絕執行包含修改資料庫結構或內容的指令。", accumulated_text)
        return

    base_db = "db_1"
    if 'db_2' in sql.upper(): base_db = "db_2"
    if 'db_3' in sql.upper(): base_db = "db_3"

    db_engine = ENGINES.get(base_db)

    try:
        df = execute_sql(sql, db_engine)

        if "Error" in df.columns and len(df) == 1:
            error_msg = df['Error'].iloc[0]
            if "Invalid object name" in error_msg or "無效的物件名稱" in error_msg:
                 yield yield_message("error", f"SQL 執行失敗：資料表或欄位不存在。\n系統生成的 SQL 僅供語法參考，請確認 Schema。\n\n詳細錯誤: {error_msg}", accumulated_text)
            else:
                yield yield_message("error", f"SQL 執行錯誤: {error_msg}", accumulated_text)
            return

        if df.empty:
            yield yield_message("error", "查詢執行成功，但沒有回傳任何資料 (Empty Result)。", accumulated_text)
            return

        row_count = len(df)
        for col in df.select_dtypes(include=['datetime', 'datetimetz']).columns:
            df[col] = df[col].astype(str)

        display_limit = 500
        table_data = df.head(display_limit).to_dict(orient="records")
        yield yield_message("table_data", table_data, extra={"row_count": row_count, "sql": sql})

        yield yield_message("progress", f"已取得 {row_count} 筆資料，正在進行分析...", accumulated_text)
        data_preview = df.head(20).to_markdown(index=False)

        analysis_prompt = f"""
        你是一個數據分析師。使用者透過 SQL 查詢取得了數據。
        請根據數據結果回答使用者的問題。

        # 使用者問題
        {user_q}

        # 查詢意圖 (Reasoning)
        {reasoning}

        # 查詢 SQL
        {sql}

        # 數據結果 (前 20 筆 / 共 {row_count} 筆)
        {data_preview}

        # 任務
        1. 針對使用者的問題，直接根據數據給出答案。
        2. 如果數據量很大，請說明這僅是前幾筆範例。
        3. 觀察數據中的趨勢或異常值（如果有的話）。
        """

        for chunk in run_llm_stream_func(analysis_prompt, model_name, max_new_tokens=2048, temperature=0.2):
            yield yield_message("text", chunk, accumulated_text)

    except Exception as e:
        logger.error(f"DB Process Error: {e}", exc_info=True)
        yield yield_message("error", f"處理過程中發生未預期的錯誤: {e}", accumulated_text)
    
