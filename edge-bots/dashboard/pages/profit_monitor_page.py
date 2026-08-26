"""Profit Monitor page."""
import streamlit as st
import requests
import pandas as pd
import plotly.graph_objects as go
from datetime import datetime

def render(api_base: str):
    st.subheader("💰 Profit Monitor")
    
    # Fetch profit monitor state
    try:
        resp = requests.get(f"{api_base}/profit", timeout=5)
        profit = resp.json()
    except Exception as e:
        st.error(f"Failed to fetch profit monitor: {e}")
        return
    
    # Current signals
    st.subheader("🎯 Confirmed Signals")
    signals = profit.get('signals', [])
    if signals:
        for s in signals:
            st.success(f"✅ {s}")
    else:
        st.info("No confirmed signals (all silent)")
    
    # Building signals
    pending = profit.get('persist', {})
    if pending:
        st.subheader("🏗️ Building Signals")
        for key, count in pending.items():
            st.write(f"• {key}: {count}/3 scans")
    
    # Near misses
    near = profit.get('near', {})
    if near:
        st.subheader("📍 Near Misses (sub-threshold)")
        for channel, desc in near.items():
            st.warning(f"⚠️ {channel}: {desc}")
    
    st.markdown("---")
    
    # Base-rate statistics
    st.subheader("📈 Channel Base Rates")
    stats = profit.get('stats', {})
    if stats:
        rows = []
        for channel, data in stats.items():
            rows.append({
                "Channel": channel,
                "Cleared": data.get('cleared', 0),
                "Confirmed": data.get('confirmed', 0),
                "Confirm Rate": f"{data.get('confirmed', 0)/max(data.get('cleared', 1), 1)*100:.1f}%",
            })
        df = pd.DataFrame(rows)
        st.dataframe(df, use_container_width=True)
        
        # Chart
        fig = go.Figure()
        fig.add_trace(go.Bar(
            x=list(stats.keys()),
            y=[v.get('cleared', 0) for v in stats.values()],
            name='Cleared',
            marker_color='#3b82f6'
        ))
        fig.add_trace(go.Bar(
            x=list(stats.keys()),
            y=[v.get('confirmed', 0) for v in stats.values()],
            name='Confirmed',
            marker_color='#22c55e'
        ))
        fig.update_layout(barmode='group', title="Channel Base Rates", height=300)
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.info("No channel statistics yet")
    
    st.markdown("---")
    
    # Run info
    runs = profit.get('runs', 0)
    st.metric("Total Runs", runs)
    st.caption(f"Last updated: {profit.get('ts', 'unknown')}")