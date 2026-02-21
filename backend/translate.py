import os
import logging
import pandas as pd
from typing import List, Callable
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger("agent")

# -----------------------
# Glossary
# -----------------------
GLOSSARY_XLSX = os.getenv("GLOSSARY_XLSX")
LANG_NAMES = {"chinese": "繁體中文", "english": "English", "khmer": "Khmer"}
DEFAULT_PAYLOAD = {"text": "", "src": "auto", "tgt": "english"}

def load_glossary(path: str):
    """載入術語表，建立雙向對照"""
    try:
        df = pd.read_excel(path).dropna(subset=["new-zh", "new-km"])
        zh2km = dict(zip(df["new-zh"].astype(str).str.strip(), df["new-km"].astype(str).str.strip()))
        km2zh = dict(zip(df["new-km"].astype(str).str.strip(), df["new-zh"].astype(str).str.strip()))
        logger.info(f"[Translate] Glossary loaded: {len(zh2km)} entries from {path}")
        return zh2km, km2zh, sorted(zh2km.keys(), key=len, reverse=True), sorted(km2zh.keys(), key=len, reverse=True)
    except Exception as e:
        logger.warning(f"[Translate] Failed to load glossary: {e}")
        return {}, {}, [], []

ZH2KM, KM2ZH, ZH_TERMS, KM_TERMS = load_glossary(GLOSSARY_XLSX)

def find_glossary_hits(source_text: str, src: str, tgt: str, max_hits: int = 12) -> List[tuple]:
    """從術語表中找出 source_text 包含的術語，回傳 [(src_term, tgt_term), ...]"""
    hits = []
    if src == "chinese" and tgt == "khmer":
        terms, mapping = ZH_TERMS, ZH2KM
    elif src == "khmer" and tgt == "chinese":
        terms, mapping = KM_TERMS, KM2ZH
    elif src == "chinese" and tgt == "english":
        terms, mapping = ZH_TERMS, {t: "" for t in ZH_TERMS}
    elif src == "khmer" and tgt == "english":
        terms, mapping = KM_TERMS, {t: "" for t in KM_TERMS}
    else:
        return hits

    for t in terms:
        if t in source_text:
            hits.append((t, mapping[t]))
            if len(hits) >= max_hits:
                break
    return hits

# -----------------------
# Prompt
# -----------------------
TRANSLATE_PROMPT = """你是一個專業翻譯器。將以下文字從{src}翻譯成{tgt}。

規則：
- 只輸出翻譯結果，不要加任何說明、備註或額外內容。
- 保留數字、URL、格式。
- 如果有提供術語表(GLOSSARY)，必須使用術語表中的對應翻譯。
- 中文輸出必須使用繁體中文(zh-Hant)，不可輸出簡體中文。

{glossary_section}
原文: {text}
翻譯:"""

def build_translate_prompt(text: str, src: str, tgt: str) -> str:
    """組裝翻譯 prompt，包含術語表"""
    hits = find_glossary_hits(text, src, tgt)
    glossary_section = ""
    if hits and any(h[1] for h in hits):
        lines = ["術語表(GLOSSARY):"]
        for s, t in hits:
            if t:
                lines.append(f"  {s} → {t}")
        glossary_section = "\n".join(lines)

    src_name = LANG_NAMES.get(src, src)
    tgt_name = LANG_NAMES.get(tgt, tgt)

    return TRANSLATE_PROMPT.format(
        src=src_name, tgt=tgt_name,
        glossary_section=glossary_section,
        text=text
    )

# -----------------------
# detect_lang (不動)
# -----------------------
def detect_lang(user_q: str, model_name: str, run_llm_func: Callable, extract_json_func: Callable) -> dict:

    prompt = f"""
    你是一個指令解析器，從用戶的問題中提取
    1. text: 要翻譯的內容
    2. src: 來源語言 
    3. tgt: 目標語言

    來源語言與目標語言只會有三種可能，分別是
    1. chinese: 簡體中文 / 繁體中文
    2. english: 英文
    3. khmer: 高棉文

    用戶輸入: {user_q}

    請回傳 JSON 格式，例如: {{"text": "內容", "src": "chinese", "tgt": "english"}}

    範例:
    1. 生日快樂的英文是什麼?
    {{"text": "生日快樂", "src": "chinese", "tgt": "english"}}

    2. May the world be as gentle to you as you are to it 是什麼意思? 
    {{"text": "May the world be as gentle to you as you are to it", "src": "english", "tgt": "chinese"}}

    3. What does "រីករាយថ្ងៃកំណើតអ្នក។" mean? 
    {{"text": "រីករាយថ្ងៃកំណើតអ្នក។", "src": "khmer", "tgt": "english"}}

    4. 翻譯成中文 រីករាយថ្ងៃកំណើតអ្នក។
    {{"text": "រីករាយថ្ងៃកំណើតអ្នក។", "src": "khmer", "tgt": "chinese"}}

    5. រីករាយថ្ងៃកំណើត的英文
    {{"text": "រីករាយថ្ងៃកំណើត", "src": "khmer", "tgt": "english"}}
    """
    try:
        response_str = run_llm_func(prompt, model_name, max_new_tokens=256, temperature=0.0)
        payload = extract_json_func(response_str)
        if not payload or not isinstance(payload, dict):
            raise ValueError("LLM parsed result is not a valid dict")
            
        return payload

    except Exception as e:
        logger.info(f"[Detect] Detect Error in text or language, {e}")
        DEFAULT_PAYLOAD['text'] = user_q
        return DEFAULT_PAYLOAD

# -----------------------
# translation (主入口)
# -----------------------
def translation(user_q: str, model_name: str, run_llm_stream_func: Callable, run_llm_func: Callable, extract_json_func: Callable):
    """
    翻譯入口（generator）：
    1. detect_lang 解析用戶意圖
    2. 術語表精確匹配 或 vLLM 翻譯
    3. stream 自然語言回應
    """
    # Step 1: 解析意圖
    payload = detect_lang(user_q, model_name, run_llm_func, extract_json_func)
    
    text = payload.get("text", "").strip()
    src = payload.get("src", "chinese")
    tgt = payload.get("tgt", "english")

    # Step 2: 翻譯
    tgt_text = ""
    if text:
        # 術語表精確匹配
        if src == "chinese" and tgt == "khmer" and text in ZH2KM:
            tgt_text = ZH2KM[text]
        elif src == "khmer" and tgt == "chinese" and text in KM2ZH:
            tgt_text = KM2ZH[text]
        else:
            # 用 vLLM 翻譯
            try:
                translate_prompt = build_translate_prompt(text, src, tgt)
                tgt_text = run_llm_func(translate_prompt, model_name, max_new_tokens=1024, temperature=0.0)
                tgt_text = tgt_text.strip()
            except Exception as e:
                logger.error(f"[Translate] vLLM translation failed: {e}")
                tgt_text = "翻譯服務執行失敗"

    # Step 3: 用自然語言 stream 回應
    src_name = LANG_NAMES.get(src, src)
    tgt_name = LANG_NAMES.get(tgt, tgt)

    response_prompt = f"""
        你是一個專業的翻譯助理。
        使用者原文："{text}"，源語言是："{src_name}"
        翻譯成{tgt_name}的結果是："{tgt_text}"

        請用自然、親切的語氣，產生一句回應，格式類似：
        "{text}" 翻譯成{tgt_name}的結果是：{tgt_text}

    """

    yield from run_llm_stream_func(response_prompt, model_name, max_new_tokens=1024, temperature=0.0)