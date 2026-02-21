import io
import re
import sys
import json
import base64
import logging
import warnings
import datetime
import textwrap
import matplotlib
import numpy as np
import pandas as pd
import seaborn as sns
from io import StringIO
import matplotlib.pyplot as plt
from typing import Callable, Generator

logger = logging.getLogger("agent")

def generate_chart(user_q: str, 
                   model_name: str, 
                   session: dict, 
                   mode: str, 
                   generate_report_data_info: Callable, 
                   generate_general_data_info: Callable,
                   GENERATE_CHART: str,
                   run_llm_stream: Callable,
                   uploaded_file_json_data: list = None) -> Generator[str, None, None]:

    try:
        # --- 1. 資料獲取與同步 ---
        df = session.get("last_dataframe")
        data_info = session.get("last_data_info")
        chart_suggestion = session.get("last_chart_suggestion")
        
        # 嘗試從 session 或 參數恢復資料
        if uploaded_file_json_data and (df is None or df.empty):
             df = pd.DataFrame(uploaded_file_json_data)

        # 優先從 session processed_dict 拿 (報表分析後)
        if mode == "da" and session.get("last_processed_dict"):
             processed = session["last_processed_dict"]
             if isinstance(processed, dict) and "dataframe" in processed:
                 df = processed["dataframe"]

        exec_data = {}
        if df is not None and not df.empty:
            exec_data = df.to_dict(orient='records')
            
            if not data_info:
                data_info = {
                    "columns": list(df.columns),
                    "shape": df.shape,
                    "sample": df.head(3).to_dict('records')
                }
            data_json = df.to_json(orient="records", force_ascii=False)

        else:
            logger.error("無可用 DataFrame")
            yield json.dumps({"type": "error", "content": "找不到可用的資料來繪圖，請先上傳檔案。"}, ensure_ascii=False) + "\n"
            return

        # --- 2. LLM 生成程式碼 ---
        chart_suggestion_str = json.dumps(chart_suggestion, ensure_ascii=False) if isinstance(chart_suggestion, dict) else (chart_suggestion or "無特定建議")
        prompt = GENERATE_CHART.format(
            user_q=user_q,
            data_info=str(data_info) if isinstance(data_info, dict) else data_info,
            data_json=data_json,
            chart_suggestion=chart_suggestion_str 
        )
        
        yield json.dumps({"type": "progress", "content": "正在構思圖表程式碼..."}, ensure_ascii=False) + "\n"

        code_accumulated = []
        for chunk in run_llm_stream(prompt, model_name, max_new_tokens=3072, temperature=0.1):
            code_accumulated.append(chunk)
            
        full_response = "".join(code_accumulated)
        code_blocks = re.findall(r'```(?:python|py)?\n(.*?)\n```', full_response, re.DOTALL)

        if not code_blocks:
            yield json.dumps({"type": "error", "content": "LLM 未生成有效的 Python 代碼區塊"}, ensure_ascii=False) + "\n"
            return
        
        

        matplotlib.use("Agg")
        warnings.filterwarnings("ignore", category=UserWarning)

        exec_globals = {
            "pd": pd, "np": np, "plt": plt, "sns": sns, 
            "json": json, "base64": base64, "io": io, 
            "datetime": datetime, "re": re, 
            "data": df,
            "df": df                
        }

        # 防呆前置 (確保 df 存在)
        preamble = textwrap.dedent("""
        try:
            if 'df' not in globals() or not isinstance(df, pd.DataFrame):
                if 'data' in globals():
                    if isinstance(data, pd.DataFrame):
                        df = data
                    elif isinstance(data, list):
                        df = pd.DataFrame(data)
        except Exception:
            pass
        """)
        exec(preamble, exec_globals)

        # --- 4. 執行與輸出 ---
        yield json.dumps({"type": "progress", "content": "正在繪製圖表..."}, ensure_ascii=False) + "\n"

        for i, code in enumerate(code_blocks):
            try:
                plt.close("all")
                old_stdout = sys.stdout
                sys.stdout = mystdout = StringIO()

                code = re.sub(r"(?s)\bdata\s*=\s*\{.*?\}", "data = df", code)
                code = re.sub(r"(?s)\bdf\s*=\s*pd\.DataFrame\(.*?\)", "df = df", code)
                code = re.sub(r"(?s)\bdata\s*=\s*pd\.DataFrame\(.*?\)", "data = df", code)
                code = re.sub(r"(plt\.rcParams\['font\.sans-serif'\].*)", r"# \1", code)
                code = re.sub(r"(plt\.rcParams\['axes\.unicode_minus'\].*)", r"# \1", code)
                code = re.sub(r"plt\.show\(\)", "", code)

                safe_font_code = "\nplt.rcParams['font.sans-serif'] = ['WenQuanYi Micro Hei', 'WenQuanYi Zen Hei', 'Droid Sans Fallback', 'Microsoft JhengHei', 'SimHei', 'Arial Unicode MS', 'sans-serif']\nplt.rcParams['axes.unicode_minus'] = False\n"
                code = code + safe_font_code

                logger.info(f"執行圖表程式碼:\n{code}")
                logger.info(f"\nType of df = {type(exec_globals.get('df'))}\nHead of df:\n{exec_globals.get('df').head()}")

                # 執行
                exec(code, exec_globals)

                captured_output = mystdout.getvalue().strip()
                sys.stdout = old_stdout

                fig = plt.gcf()
                if fig.get_axes():
                    buf = io.BytesIO()
                    # 存為 PNG
                    plt.savefig(buf, format="png", dpi=100, bbox_inches="tight", facecolor="white", edgecolor="none")
                    buf.seek(0)
                    image_base64 = base64.b64encode(buf.read()).decode()
                    
                    yield json.dumps({
                        "type": "chart",
                        "content": image_base64,
                        "title": f"圖表 {i+1}"
                    }, ensure_ascii=False) + "\n"
                    
                    plt.close()

                    if captured_output:
                        yield json.dumps({
                            "type": "text", 
                            "content": f"\n**圖表解讀 ({i+1})**\n{captured_output}\n"
                        }, ensure_ascii=False) + "\n"
                else:
                    yield json.dumps({"type": "text", "content": "⚠️ 程式執行完畢，但未產出圖表物件。"}, ensure_ascii=False) + "\n"

            except Exception as e:
                logger.error(f"執行圖表程式碼失敗: {e}", exc_info=True)
                yield json.dumps({"type": "error", "content": f"圖表生成失敗: {str(e)}"}, ensure_ascii=False) + "\n"

    except GeneratorExit:
        logger.info("Client disconnected")
        return

    except Exception as e:
        logger.error(f"Generate Chart Error: {e}", exc_info=True)
        yield json.dumps({"type": "error", "content": f"系統錯誤: {str(e)}"}, ensure_ascii=False) + "\n"