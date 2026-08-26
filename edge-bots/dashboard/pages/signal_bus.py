"""Signal Bus page."""
import streamlit as st
import requests
import pandas as pd
from datetime import datetime

def render(api_base: str):
    st.subheader("📡 Signal Bus Monitor")
    
    # Filters
    col1, col2, col3, col4 = st.columns(4)
    with col1:
        signal_type = st.selectbox("Signal Type", ["All", "funding_rate", "basis", "cross_venue_spread", "correlation", "hedge_signal"])
    with col2:
        venue = st.selectbox("Venue", ["All", "binance", "bybit", "okx", "cross", "all"])
    with col3:
        timeframe = st.selectbox("Timeframe", ["All", "1h", "4h", "12h"])
    with col4:
        limit = st.slider("Limit", 10, 500, 100)
    
    params = {"limit": limit}
    if signal_type != "All":
        params["signal_type"] = signal_type
    if venue != "All":
        params["venue"] = venue
    if timeframe != "All":
        params["timeframe"] = timeframe
    
    # Fetch signals
    try:
        resp = requests.get(f"{api_base}/signals", params=params, timeout=5)
        signals = resp.json()
    except Exception as e:
        st.error(f"Failed to fetch signals: {e}")
        return
    
    if not signals:
        st.info("No signals found")
        return
    
    # Signal stats
    st.subheader("Signal Statistics")
    try:
        resp = requests.get(f"{api_base}/signals/stats", timeout=5)
        stats = resp.json()
    except Exception as e:
        stats = {}
    
    if stats:
        col1, col2, col3, col4 = st.columns(4)
        with col1:
            st.metric("Total Messages", stats.get('total_messages', 0))
        with col2:
            st.metric("Rate/min", stats.get('rate_per_min', 0))
        with col3:
            st.metric("Disk Usage", f"{stats.get('disk_mb', 0):.2f} MB")
        with col4:
            st.metric("Sources", len(stats.get('by_source', {})))
    
    # Signal feed
    st.subheader("Live Signal Feed")
    for s in signals[:50]:
        ts = datetime.fromtimestamp(s.get('timestamp', 0)).strftime('%H:%M:%S')
        src = s.get('source', 'unknown')
        stype = s.get('signal_type', 'unknown')
        venue = s.get('venue', 'unknown')
        payload = s.get('payload', {})
        
        with st.expander(f"{ts} | {src} → {stype} | {venue}"):
            st.json(payload)
    
    # Auto-refresh
    st.markdown("---")
    st.caption("Auto-refresh every 10s")
    st.markdown("""
    <script>
        setTimeout(function() {
            window.location.reload();
        }, 10000);
    </script>
    """, unsafe_allow_html=True)