import os
import re
import json
import time
import math
import uuid
import base64
import requests
import tempfile
import pandas as pd
import streamlit as st
from PyPDF2 import PdfReader
from dotenv import load_dotenv
from datetime import datetime
from worklog import make_summary
from streamlit import runtime
from streamlit_autorefresh import st_autorefresh
from streamlit.runtime.scriptrunner import get_script_run_ctx

# ----------- Config Setting -----------
load_dotenv()
BACKEND_HOST = os.getenv("BACKEND_HOST", "localhost")
BACKEND_PORT = os.getenv("BACKEND_PORT", "5001")
AGENT_URL = f"http://{BACKEND_HOST}:{BACKEND_PORT}/agent"
FEEDBACK_URL = f"http://{BACKEND_HOST}:{BACKEND_PORT}/feedback"
FILE_EVENT_URL = f"http://{BACKEND_HOST}:{BACKEND_PORT}/file_event"
PRODUCTION_COUNTS = f"http://{BACKEND_HOST}:{BACKEND_PORT}/production_counts"


# defind maximun files
MAX_FILES = 5

# defind mode
mode_names = {
        "info": "On-Time Information",
        "chat": "General Chat",
        "da": "Data Analysis",
        "db": "Database Query",
        "erp": "ERPCore Report Query",
    }


# 
def get_client_ip():
    """
    獲取客戶端真實 IP
    1. 先嘗試抓取 Header (適用於 Nginx/Proxy 環境)
    2. 若失敗，嘗試抓取 Session Runtime (適用於內網直接連線)
    """
    remote_ip = None

    if not remote_ip:
        try:
            ctx = get_script_run_ctx()
            if ctx:
                session_info = runtime.get_instance().get_client(ctx.session_id)
                if session_info:
                    remote_ip = session_info.request.remote_ip
        except Exception:
            pass
            
    return remote_ip

def minimal_file_reading(uploaded_file):
    """
    最小化檔案讀取，只負責讀取原始內容
    所有處理邏輯都在後端
    """
    try:
        file_name = uploaded_file.name
        file_type = file_name.split(".")[-1].lower()

        if file_type in ["txt", "md"]:
            content = str(uploaded_file.read(), "utf-8")
            return {"raw_content": content, "json_data": None, "file_type": file_type}
        
        elif file_type == "json":
            content = str(uploaded_file.read(), "utf-8")
            json_obj = json.loads(content)
            return {"raw_content": content, "json_data": json_obj if isinstance(json_obj, list) else [json_obj], "file_type": "json"}
        
        elif file_type == "csv":
            uploaded_file.seek(0)
            df = pd.read_csv(uploaded_file)
            content = uploaded_file.read().decode('utf-8')
            return {"raw_content": content, "json_data": df.to_dict(orient="records"), "file_type": "csv"}
        
        elif file_type in ["xlsx", "xls"]:
            uploaded_file.seek(0)
            df = pd.read_excel(uploaded_file)
            uploaded_file.seek(0)
            content = base64.b64encode(uploaded_file.read()).decode()
            return {"raw_content": content, "json_data": df.to_dict(orient="records"), "file_type": file_type, "is_binary": True}
        
        elif file_type == "pdf":
            pdf_reader = PdfReader(uploaded_file)
            text = "\n".join([page.extract_text() for page in pdf_reader.pages])
            return {"raw_content": text, "json_data": None, "file_type": "pdf"}
        
    except Exception as e:
        st.error(f"讀取檔案失敗: {e}")
        return None

def sanitize_json_num(obj):
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            return None
        return obj
    if isinstance(obj, dict):
        return {k: sanitize_json_num(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [sanitize_json_num(v) for v in obj]
    return obj

def render_downloads(iid: str):
    files = st.session_state.get("downloads_per_interaction", {}).get(iid) or []
    if not files: return
    st.markdown("#### 下載檔案")
    for idx, f in enumerate(files):
        fname = f.get("display_name") or f.get("name") or "download"
        st.download_button(
            label=f"下載：{fname}",
            data=f.get("bytes", b""),
            file_name=fname,
            mime=f.get("mime") or "application/octet-stream",
            use_container_width=True,
            key=f"dl-{iid}-{idx}-{fname}",
        )

def render_pdf_previews(iid: str):
    pdfs = st.session_state.get("current_pdf_previews", [])
    if not pdfs: return
    st.markdown("#### PDF 預覽")
    for pdf in pdfs:
        st.markdown(f"**{pdf['filename']}**")
        pdf_base64 = pdf["content_b64"]
        pdf_display = (
            f'<embed src="data:application/pdf;base64,{pdf_base64}" '
            f'width="100%" height="700" type="application/pdf">'
        )
        st.markdown(pdf_display, unsafe_allow_html=True)


def call_agent_stream(prompt: str, mode: str, messages_key: str):

    # ---------- 基本狀態 ----------
    st.session_state.setdefault("last_chart_b64", None)
    st.session_state.last_chart_b64 = None
    st.session_state.setdefault("last_table_data", None)

    # ---------- 下載狀態 ----------
    st.session_state.setdefault("downloads_per_interaction", {})
    st.session_state.setdefault("download_btn_counter", 0)
    st.session_state.setdefault("current_interaction_files", {})
    st.session_state.setdefault("rendered_downloads_iids", set())
    st.session_state.setdefault("current_pdf_previews", [])

    # ----- 上傳檔案快取 (強制從 Session 讀取最新狀態) -----
    uploaded_files_data = st.session_state.get("uploaded_files_data", {})
    
    # ----- 歷史訊息 -----
    cleaned_history = [{"role": m["role"], "content": m["content"]} for m in st.session_state[messages_key]]

    # ----- payload -----
    payload = {
        "uid": st.session_state.user_uuid,
        "user_ip": get_client_ip(),
        "question": prompt,
        "mode": mode,
        "model_name": st.session_state.selected_model,
        "history": cleaned_history,
    }

    # 使用 all_json_data 變數名稱，並確保資料正確注入
    if mode == "da" and uploaded_files_data:
        all_json_data = []
        payload["uploaded_filenames"] = list(uploaded_files_data.keys())

        for filename, data in uploaded_files_data.items():
            if data.get("json_data") is not None:
                all_json_data.extend(data["json_data"])

        if all_json_data:
            payload["uploaded_file_json_data"] = sanitize_json_num(all_json_data)
        else:
            # 如果沒有 json_data (例如純文字檔)，嘗試傳內容
            combined_text = "\n\n".join(
                f"--- {fname} ---\n{data.get('raw_content', '')}"
                for fname, data in uploaded_files_data.items()
                if data.get("raw_content")
            )
            if combined_text:
                payload["uploaded_file_content"] = combined_text

    # ----- 串流 -----
    try:
        response = requests.post(AGENT_URL, json=payload, timeout=180, stream=True)
        response.raise_for_status()

        metadata_processed = False
        progress_placeholder = st.empty()
        interaction_id = None

        text_buffer = ""
        for chunk in response.iter_content(chunk_size=None, decode_unicode=True):
            if not chunk:
                continue

            text_buffer += chunk
            while '\n' in text_buffer:
                line, text_buffer = text_buffer.split('\n', 1)
                s = line.strip()
                if not s:
                    continue

                # 處理 METADATA
                if not metadata_processed and s.startswith("METADATA: "):
                    try:
                        metadata = json.loads(s.replace("METADATA: ", "", 1).strip())
                        interaction_id = metadata.get("interaction_id")  
                        st.session_state.last_interaction_id = interaction_id
                        st.session_state.last_response_metadata = metadata
                        metadata_processed = True
                        st.session_state.user_uid = metadata.get("uid")
                    except json.JSONDecodeError as e:
                        st.error(f"解析初始 metadata 失敗: {e}")
                    continue

                # 處理 JSON 訊息 (包含新版的 Chart)
                data = None
                msg_type = None
                try:
                    if s and s[0] in "{[":
                        data = json.loads(s)
                        if isinstance(data, dict):
                            msg_type = data.get("type")
                        else:
                            data = None
                    else:
                        data = None
                except json.JSONDecodeError:
                    data = None

                if msg_type:
                    if msg_type == "progress":
                        progress_placeholder.info(data.get("content", ""))
                        continue

                    elif msg_type == "code":
                        progress_placeholder.empty()
                        sql_content = data.get("content", "")

                        if st.session_state.get("last_response_metadata"):
                            st.session_state.last_response_metadata["sql_generated"] = sql_content
                        else:
                            st.session_state.last_response_metadata = {"sql_generated": sql_content}

                        with st.expander("SQL", expanded=True):
                            st.code(sql_content, language="sql")                       
                        continue

                    elif msg_type == "data_preview":
                        progress_placeholder.empty()
                        preview_json = data.get("content", "[]")

                        if isinstance(preview_json, str):
                            preview_data = json.loads(preview_json)
                        else:
                            preview_data = preview_json

                    elif msg_type == "table_data":
                        progress_placeholder.empty()
                        table_data = data.get("content", [])
                        row_count = data.get("row_count", 0)

                        if table_data:
                            df = pd.DataFrame(table_data)
                            st.dataframe(df, width="stretch", height=min(600, 50 + len(df) * 35))
                            st.caption(f"共 {row_count} 筆資料")
                            st.session_state.last_table_data = {
                                "data": table_data,
                                "sql": data.get("sql", ""),
                                "row_count": row_count,
                            }
                        continue

                    elif msg_type == "metadata":
                        if st.session_state.get("last_response_metadata"):
                            st.session_state.last_response_metadata.update(data.get("content", {}))
                        else:
                            st.session_state.last_response_metadata = data.get("content", {})
                        continue

                    elif msg_type == "error":
                        progress_placeholder.empty()
                        yield f"錯誤: {data.get('content', '')}\n\n"
                        continue

                    elif msg_type == "summary_text":
                        progress_placeholder.empty()
                        st.info(data.get("content", ""))
                        continue
                    
                    elif msg_type == "text":
                        # 直接輸出文字內容
                        yield data.get("content", "")
                        continue

                    elif msg_type == "chart":
                        progress_placeholder.empty()
                        chart_b64 = data.get("content", "")
                        chart_title = data.get("title", "")
                        if chart_b64:
                            try:
                                st.session_state.last_chart_b64 = chart_b64
                                meta = st.session_state.get("last_response_metadata") or {}
                                if not isinstance(meta, dict):
                                    meta = {}
                                meta = dict(meta)

                                meta["chart_image_base64"] = chart_b64
                                st.session_state.last_response_metadata = meta

                            except Exception as e:
                                st.error(f"渲染圖片失敗: {e}")
                        continue

                    elif msg_type == "file_download":
                        filename = data.get("filename") or data.get("name") or "file"
                        display_name = data.get("display_name") or filename
                        file_b64 = data.get("content_b64")
                        mime = data.get("mime") or "application/octet-stream"
                        
                        if display_name and file_b64:
                            try:
                                file_bytes = base64.b64decode(file_b64)
                                st.session_state["current_interaction_files"][display_name] = {
                                    "name": filename,
                                    "display_name": display_name,
                                    "mime": mime,
                                    "bytes": file_bytes,
                                }                                
                            except Exception as e:
                                st.warning(f"接收檔案失敗：{e}")
                        continue

                    elif msg_type == "pdf_preview":
                        filename = data.get("filename") or "PDF 預覽"
                        file_b64 = data.get("content_b64")
                            
                        if filename and file_b64:
                            try:
                                # 驗證 base64
                                base64.b64decode(file_b64, validate=True)
                                st.session_state["current_pdf_previews"].append({
                                    "filename": filename,
                                    "content_b64": file_b64
                                })
                                
                            except Exception as e:
                                st.error(f"處理 PDF 預覽失敗: {e}")
                        continue

                # 處理 FINAL_METADATA
                if s.startswith("FINAL_METADATA: "):
                    try:
                        final_metadata = json.loads(s.replace("FINAL_METADATA: ", "", 1).strip())
                        if st.session_state.get("last_response_metadata"):
                            st.session_state.last_response_metadata.update(final_metadata)
                        else:
                            st.session_state.last_response_metadata = final_metadata

                        if not interaction_id:
                            interaction_id = final_metadata.get("interaction_id") or st.session_state.get("last_interaction_id")
                        
                        # 儲存當前交互的檔案
                        if interaction_id:
                            current_files = list(st.session_state.get("current_interaction_files", {}).values())
                            current_pdfs = list(st.session_state.get("current_pdf_previews", []))
                            if current_files:
                                st.session_state["downloads_per_interaction"][interaction_id] = current_files
                            if current_pdfs:
                                st.session_state.setdefault("pdf_previews_per_interaction", {})
                                st.session_state["pdf_previews_per_interaction"][interaction_id] = current_pdfs
                    except json.JSONDecodeError as e:
                        st.error(f"解析最終 metadata 失敗: {e}")
                    continue

                # 處理舊版格式的圖表圖片 (相容性)
                if s.startswith("CHART_IMAGE_"):
                    try:
                        image_b64 = s.split(":", 1)[1].strip()
                        if image_b64.startswith("data:image"):
                            image_b64 = image_b64.split(",")[1]
                        image_bytes = base64.b64decode(image_b64)
                        st.image(image_bytes, caption="📊 圖表輸出", use_container_width=False)
                        st.session_state.last_chart_b64 = image_b64
                    except Exception as e:
                        st.error(f"圖片處理失敗：{e}")
                    continue

                # 輸出一般文字 (若不是 JSON 格式)
                if not msg_type:
                    yield s + "\n"

            if text_buffer:
                if (text_buffer.startswith("METADATA") or text_buffer.startswith("FINAL_METADATA") or text_buffer.startswith("{")):
                    pass
                else:
                    yield text_buffer
                    text_buffer = ""
        if text_buffer:
            yield text_buffer

    except requests.exceptions.RequestException as e:
        yield f"無法連線至 Agent Server：{e}"
    except Exception as e:
        yield f"call_agent_stream Error: {e}"

def send_feedback(interaction_id, point, details="", messages_key=None, message_index=None, success_msg="感謝您的回饋！"):
    """發送新的回饋格式到後端"""
    if not interaction_id:
        st.toast("無法為此訊息發送回饋。", icon="⚠️")
        return
    try:
        history_list = st.session_state.get(messages_key, [])
        current_mode = st.session_state.get("current_mode", "chat")
        relevant_history = history_list[:message_index + 1]
        feedback_with_history_json = json.dumps(relevant_history, ensure_ascii=False)

        payload = {
            "uid": st.session_state.user_uuid,
            "mode": current_mode,
            "interaction_id": interaction_id,
            "point": point,
            "fb_or_info": details,
            "feedback_with_history": feedback_with_history_json
        }

        response = requests.post(FEEDBACK_URL, json=payload, timeout=30)
        if response.ok:
            st.toast(success_msg, icon="✅")
        else:
            st.toast(f"發送回饋失敗: {response.text}", icon="❌")

    except requests.exceptions.RequestException as e:
        st.error(f"發送回饋時網路錯誤: {e}")

def render_feedback(message_index, interaction_id, message_key):
    popover = st.popover("How did I do?")
    with popover:
        with st.form(key=f"feedback_form_{message_index}", border=False):
            st.markdown(":small[Rating]")
            rating_data = st.feedback(options="stars", key=f"rating_{message_index}")
            details = st.text_area("Input Feedback (optional)", key=f"details_{interaction_id}_{message_index}", placeholder='如果想對回答做回饋\n輸入完之後就按送出回饋')

            if st.form_submit_button("Send Feedback", use_container_width=False):
                has_rating = rating_data is not None
                has_text = bool(details and details.strip())

                if not has_rating and not has_text:
                    st.warning("請至少提供評分或輸入文字內容。")
                else:
                    point_score = None
                    if has_rating:
                        user_rating = rating_data + 1
                        rl_point_map = {1: -1, 2: -1, 3: 0, 4: 1, 5: 1}
                        point_score = rl_point_map.get(user_rating, 0)
                    
                    if has_text and has_rating:
                        msg = "感謝回饋與加入紀錄"
                    
                    elif has_text and not has_rating:
                        msg = "已加入對話紀錄"

                    elif has_rating and not has_text:
                        msg = "已收到您的評分"

                    else:
                        msg = "感謝您的回饋"

                    send_feedback(interaction_id, point_score, details, message_key, message_index, success_msg=msg)
                    popover.empty()

def export_json(messages_key, mode):
    
    messages = st.session_state.get(messages_key, [])
    if not messages:
        st.warning("沒有對話紀錄可匯入")
        return
    
    conversations = []
    for i in range(0, len(messages)-1, 2):
        if messages[i]["role"] == "user" and i+1 < len(messages) and messages[i+1]["role"] == "assistant":
            user_msg = messages[i]
            assistant_message = messages[i+1]

            conversations.append({
                "id": assistant_message.get("interaction_id", "None"),
                "timestamp": assistant_message.get("timestamp", "None"),
                "ask": user_msg["content"],
                "ans": assistant_message["content"],
                "duration": assistant_message.get("metadata", {}).get("duration", 0)
            })

    export_data = {
        "export_info": {
            "export_time": datetime.now().strftime("%Y/%m/%d %H:%M:%S"),
            "mode": mode,
            "mode_name": mode_names.get(mode, mode),
            "total_messages": len(conversations),
            "ip": st.session_state.get("user_uid", "N/A")
        },
        "conversations": conversations
    }

    json_str = json.dumps(export_data, ensure_ascii=False, indent=4)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"conversation_{mode}_{timestamp}.json"

    file_size_kb = len(json_str.encode('utf-8')) / 1024
    st.success(f" 準備匯出 {len(conversations)} 組對話 ({file_size_kb:.1f} KB)")

    st.download_button(
        label="⬇下載 JSON 檔案",
        data=json_str,
        file_name=filename,
        mime="application/json",
        use_container_width=False,
        key=f"download_json_{timestamp}"
    )

def export_md(messages_key, mode):
    messages = st.session_state.get(messages_key, [])
    if not messages:
        st.warning("目前沒有對話記錄可匯出")
        return
    
    conversations = []
    for i in range(0, len(messages) - 1, 2):
        if messages[i]["role"] == "user" and i + 1 < len(messages) and messages[i + 1]["role"] == "assistant":
            user_msg = messages[i]
            assistant_msg = messages[i + 1]

            conversations.append({
                "id": assistant_msg.get("interaction_id", "N/A"),
                "timestamp": assistant_msg.get("timestamp", "N/A"),
                "ask": user_msg["content"],
                "ans": assistant_msg["content"],
                "duration": assistant_msg.get("metadata", {}).get("duration", 0)
            })


    export_time = datetime.now().strftime("%Y/%m/%d %H:%M:%S")
    user_ip = st.session_state.get("user_uid", "N/A")
    
    md_content = f"""# AI 助理對話紀錄

    **匯出時間:** {export_time}  
    **模式:** {mode_names.get(mode, mode)}  
    **對話數量:** {len(conversations)} 組  
    **IP:** {user_ip}

    ---

    """
    
    for idx, conv in enumerate(conversations, 1):
        # 處理時間格式
        duration = conv["duration"]
        if duration < 60:
            duration_text = f"{duration:.1f} 秒"
        else:
            minutes = int(duration // 60)
            seconds = int(duration % 60)
            duration_text = f"{minutes} 分 {seconds} 秒"
        
        md_content += f"""## 對話 {idx}

    **時間:** {conv["timestamp"]}  
    **ID:** {conv["id"]}

    **使用者提問:** {conv["ask"]}

    **助理回答:** {conv["ans"]}

    **⏱️ 處理時間:** {duration_text}

    ---

    """
        
    md_content += f"""
    *本記錄由 AI Assistant 自動生成* *匯出時間: {export_time}* *資料僅供參考*
    """

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"conversation_{mode}_{timestamp}.md"
    
    # 顯示檔案資訊
    file_size_kb = len(md_content.encode('utf-8')) / 1024
    st.success(f"✅ 準備匯出 {len(conversations)} 組對話 ({file_size_kb:.1f} KB)")

    st.download_button(
        label="⬇️ 下載 Markdown 檔案",
        data=md_content,
        file_name=filename,
        mime="text/markdown",
        use_container_width=False,
        key=f"download_md_{timestamp}"
    )

def get_data_count(file_data: dict) -> int:
    if not file_data:
        return 0
    
    data_list = file_data.get("json_data") or []
    return len(data_list)

# --- 初始化 session_state ---
def init_session_state():

    st.session_state.setdefault("chat_messages", [])
    st.session_state.setdefault("da_messages", [])
    st.session_state.setdefault("db_messages", [])
    st.session_state.setdefault("erp_messages", [])
    st.session_state.setdefault("uploaded_files_data", {})
    st.session_state.setdefault("selected_model", "Qwen3-30B-Instruct")
    st.session_state.setdefault("last_interaction_id", None)
    st.session_state.setdefault("last_response_metadata", {})
    st.session_state.setdefault("downloads_per_interaction", {})
    st.session_state.setdefault("rendered_downloads_iids", set())
    st.session_state.setdefault("current_pdf_previews", [])
    st.session_state.setdefault("selected_tab")
    st.session_state.setdefault("pdf_previews_per_interaction", {})
    st.session_state.setdefault("user_uuid", None)


def post_file_event(added, removed, current_files_data):
    try:
        current_files_data = current_files_data or {}
        cur_names = list(current_files_data.keys())
        first_rows = None
        if current_files_data:
            first_name = cur_names[0]
            jd = current_files_data[first_name].get("json_data")
            if isinstance(jd, list):
                first_rows = len(jd)
        
        requests.post(FILE_EVENT_URL, json={
            "action": "sync",
            "added": added,
            "removed": removed,
            "current_list": cur_names,
            "first_rows": first_rows
        }, timeout=10)
    
    except Exception as e:
        try:
            st.toast(f"回報檔案事件失敗：{e}", icon="⚠️")
        except Exception:
            pass

def design_sidebar(mode):
    """
    Design and render sidebar based on the current mode.
    
    Args:
        mode: Current operational mode (da/chat/db/erp)
    """
    
    if mode == "da":
        with st.sidebar:
            st.title("AI Assistant")
            st.info("I am an AI Assistant, and I'm happy to assist you. "
                   "Please contact the administrator if there are any errors.")
            st.selectbox(
                "Choose AI model to use",
                options=["Qwen3-30B-Instruct", "Qwen3-4B-Instruct"],
                key="selected_model"
            )
            st.divider()

            # Initialize file upload session state
            if "uploaded_files_data" not in st.session_state:
                st.session_state["uploaded_files_data"] = {}
            st.session_state.setdefault("synced_file_names", set())

            with st.expander("File Upload", expanded=True):
                # File uploader widget
                uploaded_files = st.file_uploader(
                    "Select or drag files here",
                    type=['txt', 'md', 'json', 'csv', 'xlsx', 'pdf'],
                    accept_multiple_files=True,
                    key="file_uploader"
                )
 
                # Track current widget files
                current_widget_files = {}
                if uploaded_files:
                    for uf in uploaded_files:
                        current_widget_files[uf.name] = uf
                
                # Get session files
                session_files = st.session_state["uploaded_files_data"]
                
                # A. Handle new files (in widget, not in session)
                added = []
                if current_widget_files:
                    progress_bar = None
                    for i, (fname, f_obj) in enumerate(current_widget_files.items()):
                        if fname not in session_files:
                            if not progress_bar:
                                progress_bar = st.progress(0)
                            
                            # Read and store in session
                            parsed_data = minimal_file_reading(f_obj)
                            if parsed_data:
                                session_files[fname] = parsed_data
                                added.append(fname)
                            
                            if progress_bar:
                                progress_bar.progress((i + 1) / len(current_widget_files))
                    
                    if progress_bar:
                        progress_bar.empty()

                # B. Handle removed files (in session, not in widget)
                removed = []
                # Only remove when widget exists and is initialized
                if uploaded_files is not None:
                    keys_to_remove = [k for k in session_files.keys() 
                                    if k not in current_widget_files]
                    for k in keys_to_remove:
                        del session_files[k]
                        removed.append(k)

                # Sync with backend if changes occurred
                if added or removed:
                    post_file_event(added, removed, session_files)
                    st.session_state["synced_file_names"] = set(session_files.keys())

                # Display currently loaded files
                cur_names = sorted(list(session_files.keys()))
                            
                if cur_names:
                    st.markdown("---")
                    st.markdown("**Currently loaded files:**")
                    for filename in cur_names:
                        file_data = session_files[filename]
                        json_count = get_data_count(file_data)
                        if json_count > 0:
                            st.success(f"📄 {filename} ({json_count} records)")
                        else:
                            st.info(f"📄 {filename} (text file)")
                    
                    st.caption("⚠️ To remove a file, click the 'X' next to the "
                             "filename in the upload box above.")
                
            st.divider()

    elif mode == "chat":
        with st.sidebar:
            st.title("AI Assistant")
            st.info("I am an AI Assistant, and I'm happy to assist you. "
                   "Please contact the administrator if there are any errors.")
            st.selectbox(
                "Choose AI model to use",
                options=["Qwen3-30B-Instruct", "Qwen3-4B-Instruct"],
                key="selected_model"
            )
            st.divider()

            with st.expander("Timesheet Processing", expanded=True):

                # Initialize session state for worklog
                st.session_state.setdefault("worklog_output_bytes", None)
                st.session_state.setdefault("worklog_output_name", None)
                st.session_state.setdefault("synced_worklog_names", set())
                st.session_state.setdefault("uploader_key", 0)

                worklog_summary = st.file_uploader(
                    "Select timesheet file",
                    type=['xlsx'],
                    accept_multiple_files=False,
                    key=f"work_log_uploader_{st.session_state.uploader_key}",
                    help="Supports XLSX format"
                )
                
                # Track file changes
                last_synced_set = st.session_state["synced_worklog_names"]
                current_set = {worklog_summary.name} if worklog_summary else set()
                
                added = list(current_set - last_synced_set)
                removed = list(last_synced_set - current_set)

                # Sync with backend if changes occurred
                if added or removed:
                    current_files_data = {}
                    if current_set:
                        current_files_data[list(current_set)[0]] = {"json_data": []}

                    post_file_event(added, removed, current_files_data)

                    if removed:
                        st.session_state["worklog_output_bytes"] = None
                        st.session_state["worklog_output_name"] = None
                        st.session_state.uploader_key += 1
                        st.session_state.synced_worklog_names = set()
                        st.rerun()

                st.session_state["synced_worklog_names"] = current_set

                # Check processing status
                has_file = worklog_summary is not None
                process_succeeded = st.session_state.get("worklog_output_bytes") is not None
                
                # Process button
                if st.button(
                    "Start Processing",
                    use_container_width=False,
                    disabled=(not has_file or process_succeeded)
                ):
                    message_placeholder = st.empty()
                    with st.spinner("Processing file, please wait..."):
                        try:
                            df = pd.read_excel(worklog_summary)
                            with tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx") as tmp_out:
                                out_path = tmp_out.name
                            make_summary(df, filename=out_path)

                            with open(out_path, "rb") as f:
                                file_bytes = f.read()

                            st.session_state["worklog_output_bytes"] = file_bytes
                            st.session_state["worklog_output_name"] = "timesheet_summary.xlsx"

                            try:
                                os.remove(out_path)
                            except Exception:
                                pass

                            st.rerun()

                        except Exception as e:
                            message_placeholder.error(f"Processing failed: {e}", icon="❌")

                # Display success message and download button
                if process_succeeded:
                    try:
                        processed_filename = list(st.session_state.synced_worklog_names)[0]
                        st.success(f"File '{processed_filename}' processed successfully!", icon="✅")
                    except IndexError:
                        st.success("File processed successfully!", icon="✅")

                    st.download_button(
                        label="Download File",
                        data=st.session_state["worklog_output_bytes"],
                        file_name=st.session_state.get("worklog_output_name", "timesheet_processed.xlsx"),
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        use_container_width=False,
                        key="download_worklog_btn"
                    )
                    
                    # Reset button
                    if st.button("Reset", type="secondary", use_container_width=False):
                        st.session_state["worklog_output_bytes"] = None
                        st.session_state["worklog_output_name"] = None
                        st.session_state.uploader_key += 1
                        st.session_state.synced_worklog_names = set()
                        st.toast("Reset complete", icon="🔄")
                        st.rerun()

            # Instructions
            st.caption("💡 Upload 1 Excel file, click 'Start Processing', "
                      "then download the result once processing completes.")
            st.caption(
                "Requirements:\n"
                "1. Must be an Excel file containing consolidated timesheet data\n"
                "2. Must include columns: employee_id, employee_name, hours, category"
            )
            st.divider()
            
    else:
        # For db and erp modes
        with st.sidebar:
            st.title("AI Assistant")
            st.info("I am an AI Assistant, and I'm happy to assist you. "
                   "Please contact the administrator if there are any errors.")
            st.selectbox(
                "Choose AI model to use",
                options=["Qwen3-30B-Instruct", "Qwen3-4B-Instruct"],
                key="selected_model"
            )
            st.divider()
            st.info('To upload files, please select "Data Analysis" mode')
            st.divider()


def display_production_metrics():
    """
    Display real-time production metrics from multiple production lines.
    
    This function demonstrates:
    - REST API integration with error handling
    - Streamlit metrics visualization
    - Date picker for historical data
    - Auto-refresh capability
    """
    from datetime import date
    st.session_state.setdefault("prod_date", date.today())
    
    try:
        params = {"date": st.session_state.prod_date.strftime("%Y-%m-%d")}
        response = requests.get(PRODUCTION_COUNTS, params=params, timeout=10)
        response.raise_for_status()
        data = response.json()

        if not data.get("success"):
            st.error(f"Backend error: {data.get('error', 'Unknown error')}")
            return

        production_data = data.get("data", {})
        
        # Generic production line naming
        line_a_count = production_data.get("line_a", 0)
        line_b_count = production_data.get("line_b", 0)
        line_c_count = production_data.get("line_c", 0)
        line_d_count = production_data.get("line_d", 0)

        # Group totals
        group_1_total = line_a_count + line_b_count
        group_2_total = line_c_count + line_d_count
        grand_total = group_1_total + group_2_total

        # Display metrics
        col1, col2, col3, col4, col5, col6 = st.columns(6)
        
        with col1:
            st.metric(
                label="Line A", 
                value=f"{line_a_count}", 
                help="Production line A output"
            )
        
        with col2:
            st.metric(
                label="Line B", 
                value=f"{line_b_count}", 
                help="Production line B output"
            )

        with col3:
            st.metric(
                label="Line C", 
                value=f"{line_c_count}", 
                help="Production line C output"
            )

        with col4:
            st.metric(
                label="Line D", 
                value=f"{line_d_count}", 
                help="Production line D output"
            )

        with col5:
            st.metric(
                label="Total", 
                value=f"{grand_total}", 
                help="Total daily production"
            )

        with col6:
            if st.button("⭮", use_container_width=False, help="Refresh"):
                st.rerun()
            
            picked = st.date_input(
                "Select Date", 
                value=st.session_state.prod_date, 
                format="YYYY-MM-DD"
            )
            if picked != st.session_state.prod_date:
                st.session_state.prod_date = picked
                st.rerun()

        st.divider()

    except requests.exceptions.RequestException as e:
        st.error("⚠️ Failed to fetch production data")
        st.info(f"Connection error: {str(e)}")
    except Exception as e:
        st.error("⚠️ Unexpected error occurred")
        st.info(f"Error details: {str(e)}")


action_config = {
    "chat": (
        "knowledge_base: Query company knowledge base.\n\n"
        "translation: Translate between Chinese/English/Khmer.\n\n"
        "general_chat: General conversation."
    ),
    "da": (
        "analysis_with_chart: Data analysis with visualization.\n\n"
        "generate_chart: Create charts from data.\n\n"
        "report_analysis: Analyze production reports.\n\n"
        "general_chat: Discussion about analysis results."
    ),
    "db": (
        "generate_sql: Generate SQL query for copying.\n\n"
        "metadata_query: Query database schema information.\n\n"
        "database_query: Execute query and analyze results.\n\n"
        "general_chat: Discussion about query results."
    ),
    "erp": (
        "erp_query: Fetch ERP report data.\n\n"
        "erp_analysis: Analyze ERP reports.\n\n"
        "general_chat: Discussion about results."
    )
}

title = (
    "You can specify an action prefix before your question "
    "to help the assistant understand your intent.\n\n"
    "=" * 70 + "\n\n"
)

example_text = (
    "\n\n" + "=" * 70 + "\n\n"
    "Examples:\n\n"
    "1. general_chat What's the weather like?\n\n"
    "2. translation\nTranslate this to English"
)

end = "\n\n======================================================================\n\n範例 : \n\n1. general_chat [您的問題] \n\n2. general_chat[換行][您的問題]"

with st.container():
    st.set_page_config(page_title="AI Assistant", layout="wide", page_icon="🤖") 
    st.markdown('<div id="fixed-header"></div>', unsafe_allow_html=True)
    init_session_state()

    title_text = "On-Time Production Information" if st.session_state.selected_tab == "On-Time Information" else "AI Assistant"
    st.markdown(f"<h1 style='text-align: center; margin: 0;'>{title_text}</h1>", unsafe_allow_html=True)
    _, mid, _ = st.columns([6, 10, 3])
    with mid:
        st.session_state.selected_tab = st.radio(
            "Choose Mode",
            ["On-Time Information", "General Chat", "Data Analysis", "Database Query", "ERPCore Report Query"],
            horizontal=True,
            label_visibility="collapsed",
            key="main_tab_selector"
        )
    st.divider()

if st.session_state.selected_tab == "On-Time Information":
    st_autorefresh(interval=15 * 1000, key="auto_refresh_realtime")
    st.markdown("""
    <style>
        [data-testid="stSidebar"] {
            display: none;
        }
    </style>
    """, unsafe_allow_html=True)
    
    display_production_metrics()

else:
    left_space, main_col, right_space = st.columns([2, 16, 2])
    
    with main_col:
        _, _, _, _, _, _, _, note_col, export_col = st.columns(9)

        with export_col:
            with st.popover("Export Conversation", use_container_width=False):
                col_json, col_md = st.columns(2)
                with col_json:
                    if st.button("📋 JSON", use_container_width=False, key="export_json_btn"):
                        export_json(st.session_state.get("current_messages_key", "chat_messages"),
                            st.session_state.get("current_mode", "chat"))
                with col_md:
                        if st.button("📝 Markdown", use_container_width=False, key="export_md_btn"):
                            export_md(st.session_state.get("current_messages_key", "chat_messages"),
                            st.session_state.get("current_mode", "chat"))

                st.divider()
                st.caption("JSON for programmatic processing, Markdown for reading and sharing")

        if st.session_state.selected_tab == "General Chat":
            messages_key = "chat_messages"
            mode = "chat"
            welcome_text = "General Chat、Ask Company Information、Translation"
            placeholder_text = "Ask a question..."
            st.session_state.current_messages_key = messages_key
            st.session_state.current_mode = mode 
            design_sidebar(mode)

            with note_col:
                with st.popover("Action Guide", use_container_width=False):
                    st.markdown(title + action_config.get(mode) + end)
        
        elif st.session_state.selected_tab == "Data Analysis":
            messages_key = "da_messages"
            mode = "da"
            welcome_text = "Upload files for data analysis and provide specific questions"
            placeholder_text = "Describe analysis requirements for uploaded file(s)..."
            st.session_state.current_messages_key = messages_key
            st.session_state.current_mode = mode 
            design_sidebar(mode)

            with note_col:
                with st.popover("Action Guide", use_container_width=False):
                    st.markdown(title + action_config.get(mode) + end)

        elif st.session_state.selected_tab == "Database Query":
            messages_key = "db_messages"
            mode = "db"
            welcome_text = "What database information would you like to query?"
            placeholder_text = "Ask a question about the database..."
            st.session_state.current_messages_key = messages_key
            st.session_state.current_mode = mode 
            design_sidebar(mode)

            with note_col:
                with st.popover("Action Guide", use_container_width=False):
                    st.markdown(title + action_config.get(mode) + end)
        
        else:   
            messages_key = "erp_messages"
            mode = "erp"
            welcome_text = (
                'Which ERP report would you like to query?\n'
                '• Report names should be in uppercase (e.g., REPORT_001)\n'
                '• Use complete date format: YYYY-MM-DD or YYYY/MM/DD\n'
                '• Date ranges: YYYY-MM-DD to YYYY-MM-DD'
            )
            placeholder_text = "Ask a question about ERP reports..."
            st.session_state.current_messages_key = messages_key
            st.session_state.current_mode = mode 
            design_sidebar(mode)

            with note_col:
                with st.popover("Action Guide", use_container_width=False):
                    st.markdown(title + action_config.get(mode) + end)


        st.info(welcome_text)

        # Display message history
        for i, message in enumerate(st.session_state[messages_key]):
            with st.chat_message(message["role"]):
                if "content" in message:
                    st.markdown(message["content"])

                if message["role"] == "assistant":
                    metadata = message.get("metadata", {})
                    interaction_id = message.get("interaction_id")

                    # Display table data
                    if "table_data" in metadata:
                        table_info = metadata["table_data"]
                        df = pd.DataFrame(table_info["data"])
                        st.dataframe(
                            df, 
                            use_container_width=False, 
                            height=min(400, 50 + len(df) * 35)
                        )
                        st.caption(f"📊 Total {table_info['row_count']} records")
                        st.divider()

                    # Display chart from history
                    if "chart_image_base64" in metadata and metadata["chart_image_base64"]:
                        try:
                            b64_string = metadata["chart_image_base64"]
                            image_bytes = base64.b64decode(b64_string)
                            st.image(image_bytes, caption="")
                        except Exception as e:
                            st.error(f"Failed to render chart from history: {e}")

                    # Display multiple charts
                    for ch in metadata.get("charts", []) or []:
                        if ch.get("title"):
                            st.caption(ch["title"])
                        if ch.get("image_base64"):
                            st.image(ch["image_base64"])

                    # Display generated SQL
                    if "sql_generated" in metadata:
                        is_executed = "table_data" in metadata
                        st.code(metadata["sql_generated"], language="sql")

                    # Render file downloads
                    if interaction_id:
                        render_downloads(message["interaction_id"])
                        is_latest_messages = (i == len(st.session_state[messages_key]) - 1)
                        pdfs = st.session_state.get(
                            "pdf_previews_per_interaction", {}
                        ).get(interaction_id, [])
                        
                        # Display PDF previews
                        if pdfs:
                            st.markdown("#### 📄 PDF Preview")
                            for pdf in pdfs:
                                fname = pdf["filename"]
                                b64 = pdf["content_b64"]
                                pdf_display = (
                                    f'<embed src="data:application/pdf;base64,{b64}" '
                                    f'width="100%" height="700" type="application/pdf">'
                                )

                                if is_latest_messages:
                                    st.markdown(f"**{fname}**")
                                    st.markdown(pdf_display, unsafe_allow_html=True)
                                else:
                                    with st.expander(f"👁️ Preview: {fname}"):
                                        st.markdown(pdf_display, unsafe_allow_html=True)

                    # Display processing time
                    if duration := metadata.get("duration"):
                        if duration < 60:
                            time_text = f"Processing time: {duration:.1f}s"
                        else:
                            minutes = int(duration // 60)
                            seconds = int(duration % 60)
                            time_text = f"Processing time: {minutes}m {seconds}s"

                        footer_col1, footer_col2 = st.columns([8, 2])
                        with footer_col1:
                            st.caption(time_text)

                        # Feedback and regenerate buttons
                        if interaction_id:
                            with footer_col1:
                                render_feedback(i, interaction_id, messages_key)
                            
                            with footer_col2:
                                if st.button("⭮", key=f"regen_{i}", help="Regenerate"):
                                    prev_user = None
                                    if i > 0 and st.session_state[messages_key][i-1]["role"] == "user":
                                        prev_user = st.session_state[messages_key][i-1]["content"]
                                    
                                    if prev_user:
                                        st.session_state["trigger_regan_prompt"] = prev_user
                                        st.rerun()

        # Chat input
        user_prompt = st.chat_input(placeholder_text, key="main_input")
        regan_prompt = st.session_state.pop("trigger_regan_prompt", None)
        prompt = user_prompt or regan_prompt

        if prompt:
            # Add user message
            st.session_state[messages_key].append({"role": "user", "content": prompt})
            with st.chat_message("user"):
                st.markdown(prompt)
            
            # Generate assistant response
            with st.chat_message("assistant"):
                start_time = time.time()

                # Stop button
                stop_placeholder = st.empty()
                if stop_placeholder.button(
                    "🟥", 
                    key=f"stop_btn_{int(time.time())}", 
                    help="Stop Response"
                ):
                    stop_placeholder.empty()
                    st.rerun()

                status_container = st.empty()
                files_container = st.container()
                pdf_container = st.container()

                def update_timer():
                    elapsed = time.time() - start_time
                    status_container.caption(f"Thinking... {elapsed:.1f}s")

                full_response = ""

                try:
                    with st.spinner("Thinking..."):
                        st.session_state["current_interaction_files"] = {}
                        st.session_state["current_pdf_previews"] = []

                        # Stream response from agent
                        response_chunks = []
                        for chunk in call_agent_stream(prompt, mode, messages_key, {}):
                            response_chunks.append(chunk)
                            update_timer()
                        
                        status_container.empty()
                        full_response = st.write_stream(response_chunks)
                    
                        # Display file downloads
                        if st.session_state.get("current_interaction_files"):
                            with files_container:
                                st.divider()
                                st.markdown("#### 📎 Related Files")
                                file_items = list(
                                    st.session_state["current_interaction_files"].items()
                                )
                                
                                if len(file_items) <= 2:
                                    cols = st.columns(len(file_items))
                                    for idx, (name, info) in enumerate(file_items):
                                        with cols[idx]:
                                            st.download_button(
                                                label=f"📄 {name}",
                                                data=info["bytes"],
                                                file_name=name,
                                                mime=info["mime"],
                                                key=f"dl_{st.session_state.last_interaction_id}_{idx}_{int(time.time()*1000)}",
                                                use_container_width=True
                                            )
                                else:
                                    for idx, (name, info) in enumerate(file_items):
                                        st.download_button(
                                            label=f"📄 {name}",
                                            data=info["bytes"],
                                            file_name=name,
                                            mime=info["mime"],
                                            key=f"dl_{st.session_state.last_interaction_id}_{idx}_{int(time.time()*1000)}",
                                            use_container_width=False
                                        )

                        # Display PDF previews
                        pdf_previews = st.session_state.get("current_pdf_previews", [])
                        if pdf_previews:
                            with pdf_container:
                                st.divider()
                                st.markdown("### 📄 PDF Preview")
                                for pdf in pdf_previews:
                                    st.markdown(f"**{pdf['filename']}**")
                                    pdf_base64 = pdf["content_b64"]
                                    pdf_display = (
                                        f'<embed src="data:application/pdf;base64,{pdf_base64}" '
                                        f'width="100%" height="800" type="application/pdf">'
                                    )
                                    st.markdown(pdf_display, unsafe_allow_html=True)
                                    st.divider()

                    # Store PDF previews for this interaction
                    if st.session_state.last_interaction_id and pdf_previews:
                        st.session_state.pdf_previews_per_interaction[
                            st.session_state.last_interaction_id
                        ] = pdf_previews

                    # Save assistant message
                    assistant_message = {
                        "role": "assistant",
                        "content": full_response,
                        "interaction_id": st.session_state.last_interaction_id,
                        "metadata": st.session_state.last_response_metadata,
                        "timestamp": datetime.now().strftime("%Y/%m/%d %H:%M:%S")
                    }
                    
                    st.session_state[messages_key].append(assistant_message)
                    st.rerun()
                
                except Exception as e:
                    error_msg = f"⚠️ Error occurred during generation: {str(e)}"
                    st.error(error_msg)
                    st.session_state[messages_key].append({
                        "role": "assistant",
                        "content": error_msg,
                        "metadata": {"error": True},
                        "timestamp": datetime.now().strftime("%Y/%m/%d %H:%M:%S")
                    })
                    time.sleep(2)
                    st.rerun()
                
                finally:
                    stop_placeholder.empty()