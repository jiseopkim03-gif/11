import streamlit as st
import pandas as pd
import re
from datetime import datetime, date
import plotly.express as px
import os

# --- Functions ---

def parse_log(lines):
    # regex for TIMESTAMP - FlexLM formats vary: M/D/YYYY, D/M/YYYY, etc.
    ts_re = re.compile(r"^\s*(\d+:\d+:\d+)\s+\((?:lmgrd|cdslmd)\)\s+TIMESTAMP\s+(\d+/\d+/\d+)")
    # regex for OUT/IN - Flexible space handling
    event_re = re.compile(r"^\s*(\d+:\d+:\d+)\s+\(cdslmd\)\s+(OUT|IN):\s+\"([^\"]+)\"\s+([^@]+@[^\s]+)")
    
    first_date_str = None
    # First pass: Find the first TIMESTAMP
    for line in lines:
        ts_match = ts_re.search(line)
        if ts_match:
            first_date_str = ts_match.group(2)
            break
    
    current_date_str = first_date_str or "1/1/2025"
    data = []
    active_sessions = {} # key: (feature, user_host), value: list of start_times

    for line in lines:
        ts_match = ts_re.search(line)
        if ts_match:
            current_date_str = ts_match.group(2)
            continue
        
        event_match = event_re.search(line)
        if event_match:
            time_str, action, feature, user_host = event_match.groups()
            
            # Attempt parsing with multiple common date formats
            dt = None
            for fmt in ["%m/%d/%Y %H:%M:%S", "%d/%m/%Y %H:%M:%S", "%Y/%m/%d %H:%M:%S"]:
                try:
                    dt = datetime.strptime(f"{current_date_str} {time_str}", fmt)
                    break
                except ValueError:
                    continue
            
            if not dt:
                continue

            key = (feature, user_host)
            
            if action == "OUT":
                if key not in active_sessions:
                    active_sessions[key] = []
                active_sessions[key].append(dt)
                
                data.append({
                    "Timestamp": dt,
                    "Action": "OUT",
                    "Feature": feature,
                    "User": user_host,
                    "Duration_Hrs": 0.0
                })
            elif action == "IN":
                starts = active_sessions.get(key, [])
                duration = 0.0
                if starts:
                    start_time = starts.pop(0)
                    duration = (dt - start_time).total_seconds() / 3600.0
                    if not starts:
                        del active_sessions[key]
                
                data.append({
                    "Timestamp": dt,
                    "Action": "IN",
                    "Feature": feature,
                    "User": user_host,
                    "Duration_Hrs": max(0.0, duration) # Ensure no negative duration
                })
                
    return pd.DataFrame(data), active_sessions

# --- UI Layout ---

st.set_page_config(page_title="OrCAD License Dashboard", layout="wide")
st.title("📊 OrCAD 라이선스 사용 분석 대시보드")

st.sidebar.header("📁 데이터 및 필터 설정")
uploaded_file = st.sidebar.file_uploader("FlexLM 로그 파일(debug.log)을 업로드하세요.", type=["log", "txt"])

log_content = None
if uploaded_file is not None:
    raw_data = uploaded_file.getvalue()
    for enc in ["utf-8", "cp949", "latin-1"]:
        try:
            log_content = raw_data.decode(enc).splitlines()
            break
        except UnicodeDecodeError:
            continue
else:
    local_log = "/home/ubuntu/upload/debug.log"
    if os.path.exists(local_log):
        try:
            with open(local_log, "r", encoding="cp949") as f:
                log_content = f.readlines()
        except:
            with open(local_log, "r", encoding="utf-8", errors="replace") as f:
                log_content = f.readlines()
        st.sidebar.info("기본 로그 파일을 사용 중입니다.")

if log_content:
    df, active_sessions = parse_log(log_content)
    
    if not df.empty:
        # --- Date Range Filter in Sidebar ---
        min_date = df["Timestamp"].min().date()
        max_date = df["Timestamp"].max().date()
        
        st.sidebar.markdown("---")
        st.sidebar.subheader("📅 분석 기간 선택")
        date_range = st.sidebar.date_input(
            "분석할 시작일과 종료일을 선택하세요.",
            value=(min_date, max_date),
            min_value=min_date,
            max_value=max_date
        )
        
        # Filter dataframe based on date range
        if isinstance(date_range, tuple) and len(date_range) == 2:
            start_date, end_date = date_range
            # Convert to datetime for comparison
            mask = (df["Timestamp"].dt.date >= start_date) & (df["Timestamp"].dt.date <= end_date)
            filtered_df = df.loc[mask]
        else:
            filtered_df = df
            start_date, end_date = min_date, max_date

        # 1. Summary Metrics
        st.subheader(f"📌 주요 지표 ({start_date} ~ {end_date})")
        col1, col2, col3, col4 = st.columns(4)
        
        total_users = filtered_df["User"].nunique()
        # Active sessions are always "current", but we show CaptureCIS only as requested
        active_capture_cis = {k: v for k, v in active_sessions.items() if "capturecis" in k[0].lower()}
        currently_active_count = sum(len(v) for v in active_capture_cis.values())
        
        total_checkouts = len(filtered_df[filtered_df["Action"] == "OUT"])
        total_duration = filtered_df["Duration_Hrs"].sum()
        
        col1.metric("총 사용자 수", f"{total_users:,} 명")
        col2.metric("현재 사용 중 (CaptureCIS)", f"{currently_active_count:,} 명")
        col3.metric("기간 내 호출(OUT)", f"{total_checkouts:,} 회")
        col4.metric("기간 내 누적 사용", f"{total_duration:,.1f} 시간")
        
        # 2. Charts Row
        st.subheader("📈 통계 시각화")
        c1, c2 = st.columns(2)
        
        with c1:
            # Usage Statistics per User (Based on filtered data)
            usage_stats = filtered_df[filtered_df["Action"] == "IN"].groupby("User")["Duration_Hrs"].sum().reset_index()
            usage_stats = usage_stats.sort_values(by="Duration_Hrs", ascending=False).head(15)
            if not usage_stats.empty:
                fig_bar = px.bar(usage_stats, x="User", y="Duration_Hrs", 
                                 title=f"상위 15명 누적 사용 시간 ({start_date} ~ {end_date})",
                                 labels={"Duration_Hrs": "사용 시간 (시간)", "User": "사용자"},
                                 color="Duration_Hrs", color_continuous_scale="Viridis")
                st.plotly_chart(fig_bar, use_container_width=True)
            else:
                st.info("선택한 기간에 반납(IN) 데이터가 없습니다.")
            
        with c2:
            # Usage over time (Checkouts per day - Always show trend for context or filtered?)
            filtered_df['Date'] = filtered_df['Timestamp'].dt.date
            daily_checkouts = filtered_df[filtered_df["Action"] == "OUT"].groupby('Date').size().reset_index(name='Count')
            if not daily_checkouts.empty:
                fig_line = px.line(daily_checkouts, x='Date', y='Count', 
                                   title="일자별 라이선스 호출 횟수 (선택 기간)",
                                   labels={"Count": "호출 횟수", "Date": "날짜"},
                                   markers=True)
                st.plotly_chart(fig_line, use_container_width=True)
            else:
                st.info("선택한 기간에 호출(OUT) 데이터가 없습니다.")
            
        # 3. Currently Active Users Table (Always shows current state)
        st.subheader("🟢 현재 CaptureCIS 사용 중인 사용자 (실시간)")
        if active_capture_cis:
            active_data = []
            for (feat, user), starts in active_capture_cis.items():
                for start in starts:
                    active_data.append({
                        "사용자": user,
                        "기능": feat,
                        "시작 시간": start.strftime("%Y-%m-%d %H:%M:%S")
                    })
            st.dataframe(pd.DataFrame(active_data), use_container_width=True)
        else:
            st.write("현재 CaptureCIS 사용 중인 사용자가 없습니다.")
            
        # 4. Detailed Data Table
        st.subheader(f"📄 상세 로그 내역 (선택 기간 내 최근 100건)")
        st.dataframe(filtered_df.sort_values(by="Timestamp", ascending=False).head(100), use_container_width=True)
        
    else:
        st.error("⚠️ 로그 파일 분석 실패: 유효한 OUT/IN 데이터를 찾을 수 없습니다.")
else:
    st.info("로그 파일을 업로드하거나 서버의 debug.log 파일을 확인하세요.")
