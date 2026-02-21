import re
import pandas as pd
import numpy as np
import logging
import calendar
from typing import Generator
from datetime import datetime, timedelta

logger = logging.getLogger("agent")

def report_preprocessing(user_q: str, data: pd.DataFrame) -> dict:
    """
    將報表資料整理成機器好讀取的格式
    1. 從 user_q 解析時間範圍
    2. 根據時間範圍從報表提取資料
    3. 將資料整理成機器好讀取得格式
    """
    pass

def generate_report_data_info(processed: dict) -> str:
    """
    根據處理完的資料，生成統計摘要
    包含:
    - 時間範圍
    - kpi
    - 異常值偵測 (基於 Z-score)
    - 趨勢分析
    """
    
    pass

def report_analysis_stream(user_q: str, df: pd.DataFrame, model_name: str, session, run_llm_stream_func, ANALYZE_REPORT_STREAM: str) -> Generator[dict, None, None]:
    try:
        
        yield {"type": "text", "content": "正在預處理報表數據...\n"}
        processed_dict = report_preprocessing(user_q, df)

        yield {"type": "text", "content": "預處理完成，開始分析...\n\n"}
        data_info = generate_report_data_info(processed_dict)

        if "session" in locals():
            session["last_processed_dict"] = processed_dict
            session["last_data_info"] = data_info

        prompt = ANALYZE_REPORT_STREAM.format(
            user_question=user_q,
            report_content=data_info
        )

        for chunk in run_llm_stream_func(prompt, model_name, max_new_tokens=4096, temperature=0.0):
            yield {"type": "text", "content": chunk}

        yield {"type": "text", "content": "\n\n---\n"}
        yield {"type": "chart_suggestion", "processed_data": processed_dict}

    except Exception as e:
        logger.error(f"報表分析失敗: {e}", exc_info=True)
        yield {"type": "error", "content": f"分析報表時發生錯誤: {str(e)}"}
