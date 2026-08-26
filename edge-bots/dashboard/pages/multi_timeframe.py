"""Multi-Timeframe Analysis page."""
import streamlit as st
import requests
import pandas as pd
import plotly.graph_objects as go

def render(api_base: str):
    st.subheader("📊 Multi-Timeframe Analysis")
    
    # Bot selector
    try:
        resp = requests.get(f"{api_base}/bots", timeout=5)
        bots = resp.json()
    except Exception as e:
        st.error(f"Failed to fetch bots: {e}")
        return
    
    base_bots = sorted(set(data['bot'] for data in bots.values()))
    selected_bot = st.selectbox("Select Bot", base_bots)
    
    # Fetch all timeframes for selected bot
    timeframes = ["1h", "4h", "12h"]
    tf_data = {}
    for tf in timeframes:
        try:
            resp = requests.get(f"{api_base}/bots/{selected_bot}", params={"timeframe": tf}, timeout=5)
            tf_data[tf] = resp.json().get('metrics', {})
        except Exception:
            tf_data[tf] = {}
    
    # Comparison table
    st.subheader(f"{selected_bot.upper()} — Timeframe Comparison")
    
    rows = []
    for tf in timeframes:
        m = tf_data.get(tf, {})
        rows.append({
            "Timeframe": tf,
            "Equity": f"${m.get('equity', 0):,.2f}",
            "PnL": f"{m.get('pnl', 0):+.2f}",
            "Open Pos": m.get('open_positions', 0),
            "Closed": m.get('closed_trades', 0),
            "Win Rate": f"{m.get('win_rate', 0)*100:.1f}%" if m.get('win_rate') else "—",
            "Scans": m.get('scans', 0),
            "Fee Drag %": f"{m.get('fee_drag_pct', 0):.1f}%",
            "Basis Drag %": f"{m.get('basis_drag_pct', 0):.1f}%",
        })
    
    df = pd.DataFrame(rows)
    st.dataframe(df, use_container_width=True)
    
    # Charts
    st.markdown("---")
    col1, col2 = st.columns(2)
    
    with col1:
        # Equity by timeframe
        fig = go.Figure()
        fig.add_trace(go.Bar(
            x=[tf for tf in timeframes],
            y=[tf_data[tf].get('equity', 0) for tf in timeframes],
            name='Equity',
            marker_color='#3b82f6'
        ))
        fig.update_layout(title="Equity by Timeframe", height=300)
        st.plotly_chart(fig, use_container_width=True)
    
    with col2:
        # PnL by timeframe
        fig = go.Figure()
        fig.add_trace(go.Bar(
            x=[tf for tf in timeframes],
            y=[tf_data[tf].get('pnl', 0) for tf in timeframes],
            name='PnL',
            marker_color=['#ef4444' if tf_data[tf].get('pnl', 0) < 0 else '#22c55e' for tf in timeframes]
        ))
        fig.update_layout(title="PnL by Timeframe", height=300)
        st.plotly_chart(fig, use_container_width=True)
    
    # Win rate comparison
    st.subheader("Win Rate by Timeframe")
    fig = go.Figure()
    for tf in timeframes:
        wr = tf_data[tf].get('win_rate')
        if wr:
            fig.add_trace(go.Bar(
                x=[tf],
                y=[wr * 100],
                name=tf,
                text=[f"{wr*100:.1f}%"],
                textposition='auto'
            ))
    fig.update_layout(title="Win Rate (%)", height=250)
    st.plotly_chart(fig, use_container_width=True)
    
    # Fee/Basis drag comparison
    st.subheader("Fee & Basis Drag by Timeframe")
    fig = go.Figure()
    fig.add_trace(go.Bar(
        x=timeframes,
        y=[tf_data[tf].get('fee_drag_pct', 0) for tf in timeframes],
        name='Fee Drag %',
        marker_color='#ef4444'
    ))
    fig.add_trace(go.Bar(
        x=timeframes,
        y=[tf_data[tf].get('basis_drag_pct', 0) for tf in timeframes],
        name='Basis Drag %',
        marker_color='#f97316'
    ))
    fig.update_layout(barmode='group', title="Drag Components (%)", height=300)
    st.plotly_chart(fig, use_container_width=True)
    
    # Per-timeframe trade detail
    st.markdown("---")
    st.subheader("Trade Detail by Timeframe")
    for tf in timeframes:
        try:
            resp = requests.get(f"{api_base}/bots/{selected_bot}/pnl", params={"timeframe": tf}, timeout=5)
            pnl_data = resp.json()
        except Exception:
            pnl_data = {}
        
        if pnl_data:
            with st.expander(f"{tf} Detail"):
                col1, col2 = st.columns(2)
                with col1:
                    st.metric("PnL", f"{pnl_data.get('total_pnl', 0):+.4f}")
                    st.metric("Fees", f"{pnl_data.get('total_fees', 0):.4f}")
                    st.metric("Basis", f"{pnl_data.get('total_basis', 0):.4f}")
                    st.metric("Funding", f"{pnl_data.get('total_funding', 0):.4f}")
                with col2:
                    st.metric("Trades", pnl_data.get('closed_trades', 0))
                    st.metric("Open", pnl_data.get('open_positions', 0))
                
                # By reason
                by_reason = pnl_data.get('by_reason', {})
                if by_reason:
                    reason_df = pd.DataFrame([
                        {"Reason": k, "Count": v['count'], "PnL": v['pnl'], "Fees": v['fees']}
                        for k, v in by_reason.items()
                    ])
                    st.dataframe(reason_df, use_container_width=True)