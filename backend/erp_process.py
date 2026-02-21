import os
import re
import json
import math
import logging
import concurrent.futures
from dotenv import load_dotenv
from datetime import datetime
from typing import List, Dict, Callable, Generator

load_dotenv()
logger = logging.getLogger("agent")

GET_API_CS_PATH = os.getenv("GET_API_CS_PATH")

class SmartContextManager:
    def __init__(self, threshold: int = 15000):
        self.threshold = threshold

    def clean_json(self, data: Dict) -> str:
        return json.dumps(data, ensure_ascii=False, separators=(',', ':'))
    
    def check_size(self, data: Dict) -> dict:
        json_str = self.clean_json(data)
        length = len(json_str)
        if length < self.threshold:
            return {"is_oversize": False, "content": json_str, "length": length}
        else:
            return {"is_oversize": True, "content": data, "length": length}
        
    def chunk_data(self, json_data: Dict, chunk_size: int = 50) -> List[str]:
        chunks = []
        reports = json_data.get("reports", [])
        
        for report in reports:
            report_name = report.get("report_name", "Unknown")
            raw_data = report.get("data", [])
            target_list = []

            def find_largest_list(obj):
                max_list = []
                if isinstance(obj, list):
                    max_list = obj
                    return max_list
                
                if isinstance(obj, dict):
                    for key, value in obj.items():
                        found = find_largest_list(value)
                        if len(found) > len(max_list):
                            max_list = found
                return max_list
            
            target_list = find_largest_list(raw_data)

            if not target_list:
                logger.warning(f"[SmartContext] 在 '{report_name}' 中找不到任何 List，無法切割。")
                chunks.append(self.clean_json(report))
                continue

            logger.info(f"[SmartContext] 成功鎖定目標 List (長度 {len(target_list)}) 進行切割。")
            total_items = len(target_list)
            num_chunks = math.ceil(total_items / chunk_size)
            if num_chunks == 0: num_chunks = 1
            for i in range(num_chunks):
                start = i * chunk_size
                end = start + chunk_size
                batch = target_list[start:end]
                
                fragment = {
                    "report": report_name, 
                    "part": f"{i+1}/{num_chunks}", 
                    "data_fragment": batch
                }
                chunks.append(self.clean_json(fragment))
                
        return chunks

context_manager = SmartContextManager(threshold=15000)

   
def get_api(user_q: str, run_llm_func: Callable, cs_file_path: str = GET_API_CS_PATH):
    current_date = datetime.now().strftime("%Y-%m-%d")
    
    with open(cs_file_path, "r", encoding="utf-8") as f:
        cs_content = f.read()

    prompt = f"""
    
    """


    result = run_llm_func(prompt, model_name="Qwen3-30B-Instruct", max_new_tokens=512, temperature=0.0)
    try:
        result = json.loads(result)
    except Exception as e:
        logger.info(f"result change type error")

    return result

def fetch_erp_data_from_url(api: str, session_state: dict, initialize_erp_session: Callable):

    session = session_state.get("ERP_SESSION")
    if not session:
        logger.info("Session 不存在，執行登入...")
        session = initialize_erp_session()

        if session:
            session_state["ERP_SESSION"] = session
        else:
            return {"error": "登入失敗，無法獲取資料"}

    try:
        logger.info(f"正在抓取 API: {api}")
        response = session.get(api, timeout=30)
        
        if response.status_code == 401:
            logger.info("Session 過期，重新登入...")
            session = initialize_erp_session()
            if session:
                session_state["ERP_SESSION"] = session
                response = session.get(api, timeout=30)
            else:
                return {"error": "重新登入失敗，無法獲取資料"}

        if response.status_code == 200:
            return response.json() 

        else:
            return {"error": f"API 請求失敗，狀態碼: {response.status_code}"}

    except Exception as e:
        logger.error(f"連線錯誤: {e}")
        return {"error": f"連線錯誤: {str(e)}"}

def erp_query(user_q: str, session_state: dict, run_llm_func: Callable, run_llm_stream_func: Callable, model_name: str, accumulated_text: list, ERP_QUERY: str, erp_session_lock, initialize_erp_session: Callable) -> Generator[str, None, None]:
    
    # 初始化變數，防止 UnboundLocalError
    chunks = [] 
    
    # 步驟 1: 取得 API
    result = get_api(user_q, run_llm_func)
    logger.info(f"[GET API (query)]: {result}")
    reports = result.get("reports") or []
    if not reports:
        yield json.dumps({"type": "error", "content": "錯誤: 沒有找到任何報表 API。"}, ensure_ascii=False) + "\n"
        return

    # 步驟 2: 抓取資料
    combined_data = None
    if reports:
        report_names = [report.get("report_name") for report in reports if report.get("report_name")]
        pretty_names = "、".join(report_names)
        yield json.dumps({"type": "progress", "content": f"開始查詢報表 {pretty_names} 的數據...\n"}, ensure_ascii=False) + "\n"

        combined_data = {"reports": []}
        with erp_session_lock:
            for report in reports:
                api = report.get("api")
                report_name = report.get("report_name")
                if not api or not report_name: continue
                json_data = fetch_erp_data_from_url(api, session_state, initialize_erp_session)
                if "error" in json_data:
                    yield json.dumps({"type": "error", "content": f"錯誤（{report_name}）: {json_data['error']}\n"}, ensure_ascii=False) + "\n"
                    return
                combined_data["reports"].append({"report_name": report_name, "api": api, "data": json_data})
        
        session_state["last_report_data"] = combined_data
        session_state["last_report_data_names"] = report_names

    else:
        # 使用快取
        combined_data = session_state.get("last_report_data")
        if not combined_data:
            yield json.dumps({"type": "error", "content": "無資料可查詢。"}, ensure_ascii=False) + "\n"
            return
        yield json.dumps({"type": "progress", "content": "使用快取資料查詢...\n"}, ensure_ascii=False) + "\n"

    if not combined_data or not combined_data.get("reports"):
        yield json.dumps({"type": "error", "content": "錯誤: 無法取得有效的數據。"}, ensure_ascii=False) + "\n"
        return

    # 步驟 3: 判斷大小並分流
    check_result = context_manager.check_size(combined_data)

    # --- 路徑 A: 資料量小，直接查詢 ---
    if not check_result["is_oversize"]:
        logger.info(f"[ERP Query] 資料量 {check_result['length']} chars，直接回應。")
        yield json.dumps({"type": "progress", "content": "正在整理數據...\n"}, ensure_ascii=False) + "\n"
        
        prompt = ERP_QUERY.format(user_q=user_q, data_info=check_result["content"])
        for chunk in run_llm_stream_func(prompt, model_name, max_new_tokens=4096, temperature=0.0):
            yield chunk
            accumulated_text.append(chunk)

    # --- 路徑 B: 資料量大，並行 Map-Reduce (查詢模式) ---
    else:
        logger.info(f"[ERP Query] 資料量 {check_result['length']} chars，啟動並行檢索模式。")
        
        # 使用新版的 chunk_data (確保能抓到動態 Key)
        chunks = context_manager.chunk_data(combined_data, chunk_size=50)
        total_chunks = len(chunks)
        
        yield json.dumps({"type": "progress", "content": f"數據量較大，正在分批檢索 {total_chunks} 個區塊...\n"}, ensure_ascii=False) + "\n"

        partial_results = []
        
        # 定義 Map 函數 (查詢專用)
        def process_query_chunk(index, chunk_str):
            # 這裡的 Prompt 專注於「找答案」而非「找異常」
            map_prompt = f"""
            [任務] 這是大型資料庫的片段 ({index+1}/{total_chunks})。
            [使用者問題] {user_q}
            [數據片段] {chunk_str}
            
            請在數據中搜尋與問題相關的資訊。
            - 若找到相關數據：請提取並簡述（例如：找到訂單X，數量Y）。
            - 若此片段無關：請回覆「無相關資料」。
            """
            return run_llm_func(map_prompt, model_name, max_new_tokens=512, temperature=0.0)

        # 啟動並行處理 (4線程)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
            # 建立 Future 對應索引的字典
            future_to_index = {executor.submit(process_query_chunk, i, chunk): i for i, chunk in enumerate(chunks)}
            
            completed_count = 0
            for future in concurrent.futures.as_completed(future_to_index):
                completed_count += 1
                try:
                    res = future.result()
                    # 只保留有用的資訊，減少雜訊
                    if "無相關資料" not in res:
                        partial_results.append(f"--- 片段 {future_to_index[future]+1} 發現 ---\n{res}")
                    
                    yield json.dumps({"type": "progress", "content": f"已檢索片段 {completed_count}/{total_chunks}...\n"}, ensure_ascii=False) + "\n"
                except Exception as exc:
                    logger.error(f"片段檢索失敗: {exc}")

        # 整合 (Reduce)
        yield json.dumps({"type": "progress", "content": "正在彙整查詢結果...\n"}, ensure_ascii=False) + "\n"
        
        if not partial_results:
            all_notes = "在所有資料片段中，均未發現與問題直接相關的數據。"
        else:
            # 排序：根據片段編號排序，讓邏輯連貫
            partial_results.sort(key=lambda x: int(re.search(r"片段 (\d+)", x).group(1)) if re.search(r"片段 (\d+)", x) else 0)
            all_notes = "\n".join(partial_results)
        
        # 使用 ERP_QUERY 做最終回答
        reduce_prompt = ERP_QUERY.format(
            user_q=user_q,
            data_info=all_notes
        )
        
        for chunk in run_llm_stream_func(reduce_prompt, model_name, max_new_tokens=4096, temperature=0.0):
            yield chunk
            accumulated_text.append(chunk)


def erp_analysis(user_q: str, session_state: dict, run_llm_func: Callable, run_llm_stream_func: Callable, model_name: str, accumulated_text: list, ERP_ANALYSIS: str, erp_session_lock, initialize_erp_session: Callable) -> Generator[str, None, None]:
    
    result = get_api(user_q, run_llm_func)
    logger.info(f"[GET API (analysis)] API (analysis): {result}")
    reports = result.get("reports") or []
    if not reports:
        yield json.dumps({"type": "error", "content": "錯誤: 沒有找到任何報表 API，請確認問題中有包含報表代號。"}, ensure_ascii=False) + "\n"
        return

    combined_data = None
    if reports:
        report_names = [report.get("report_name") for report in reports if report.get("report_name")]
        pretty_names = "、".join(report_names)
        yield json.dumps({"type": "progress", "content": f"偵測到需要獲取新的報表資料（{pretty_names}）...\n"}, ensure_ascii=False) + "\n"

        combined_data = {"reports": []}
        with erp_session_lock:
            for report in reports:
                api = report.get("api")
                report_name = report.get("report_name")
                if not api or not report_name:
                    yield json.dumps({"type": "error", "content": f"錯誤: 解析 {report} 時缺少 api 或 report_name。"}, ensure_ascii=False) + "\n"
                    return

                json_data = fetch_erp_data_from_url(api, session_state, initialize_erp_session)
                if "error" in json_data:
                    yield json.dumps({"type": "error", "content": f"錯誤（{report_name}）: {json_data['error']}\n"}, ensure_ascii=False) + "\n"
                    return

                combined_data["reports"].append({
                    "report_name": report_name,
                    "api": api,
                    "data": json_data,
                })

        session_state["last_report_data"] = combined_data
        session_state["last_report_data_names"] = report_names

    else:
        combined_data = session_state.get("last_report_data")
        if not combined_data:
            yield json.dumps({"type": "error", "content": "錯誤: 目前沒有可用的報表資料，請先指定要分析的報表。"}, ensure_ascii=False) + "\n"
            return

        last_names = session_state.get("last_report_data_names") or []
        pretty_names = "、".join(last_names) if last_names else "先前查詢的報表"
        yield json.dumps({"type": "progress", "content": f"使用已快取的 {pretty_names} 資料進行整合分析...\n"}, ensure_ascii=False) + "\n"

    if not combined_data or not combined_data.get("reports"):
        yield json.dumps({"type": "error", "content": "錯誤: 無法取得有效的分析數據。"}, ensure_ascii=False) + "\n"
        return

    check_result = context_manager.check_size(combined_data)
    if not check_result["is_oversize"]:
        logger.info(f"[ERP] 資料量 {check_result['length']} chars，直接分析。")
        yield json.dumps({"type": "progress", "content": "正在進行分析...\n"}, ensure_ascii=False) + "\n"
        
        prompt = ERP_ANALYSIS.format(
            user_q=user_q,
            data_info=check_result["content"], 
        )

        for chunk in run_llm_stream_func(prompt, model_name, max_new_tokens=4096, temperature=0.2):
            yield chunk
            accumulated_text.append(chunk)

    else:
        logger.info(f"[ERP] 資料量 {check_result['length']} chars，啟動分批閱讀模式。")
        
        chunks = context_manager.chunk_data(combined_data, chunk_size=50)
        total_chunks = len(chunks)
        
        yield json.dumps({"type": "progress", "content": f"資料量龐大 ({check_result['length']} 字)，正在分批閱讀 {total_chunks} 個片段，這需要一點時間...\n"}, ensure_ascii=False) + "\n"

        partial_insights = []
        def process_single_chunk(index, chunk_str):
            map_prompt = f"""
            [任務] 快速掃描數據片段 ({index+1}/{total_chunks}) 並標記重點。
            [問題] {user_q}
            [數據] {chunk_str}
            [要求]
            1. 僅列出異常值或與問題高度相關的數據。
            2. 若無異常，回覆「無特殊發現」。
            3. 不要寫結語。
            """
            result = run_llm_func(map_prompt, model_name, max_new_tokens=512, temperature=0.1)
            return f"--- 片段 {index+1} ---\n{result}"
        

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
            # 提交所有任務
            future_to_index = {executor.submit(process_single_chunk, i, chunk): i for i, chunk in enumerate(chunks)}
            
            completed_count = 0
            for future in concurrent.futures.as_completed(future_to_index):
                completed_count += 1
                idx = future_to_index[future]
                try:
                    insight = future.result()
                    partial_insights.append(insight)
                    # 更新前端進度
                    yield json.dumps({"type": "progress", "content": f"已完成分析片段 {completed_count}/{total_chunks}...\n"}, ensure_ascii=False) + "\n"
                except Exception as exc:
                    logger.error(f"片段 {idx+1} 處理失敗: {exc}")
                    partial_insights.append(f"--- 片段 {idx+1} ---\n(分析失敗)")

        # 3. 排序 (因為並行處理完成順序不一定，我們把它排回來比較好閱讀)
        # partial_insights 裡的字串開頭是 "--- 片段 X ---"，稍微粗暴但有效
        partial_insights.sort(key=lambda x: int(re.search(r"片段 (\d+)", x).group(1)) if re.search(r"片段 (\d+)", x) else 0)

        # 4. 整合 (Reduce)
        yield json.dumps({"type": "progress", "content": "正在統整所有發現並撰寫報告...\n"}, ensure_ascii=False) + "\n"
        
        all_notes = "\n".join(partial_insights)
        
        reduce_prompt = f"""
        你是一個 ERP 分析專家。這是對大型報表的分段掃描結果。
        請根據這些筆記，回答使用者問題並總結整體趨勢。
        
        [使用者問題]: {user_q}
        
        [掃描筆記]:
        {all_notes}
        """
        
        for chunk in run_llm_stream_func(reduce_prompt, model_name, max_new_tokens=4096, temperature=0.2):
            yield chunk
            accumulated_text.append(chunk)
    