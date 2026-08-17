"""Bot Deep Dive page."""
import streamlit as st
import requests
import pandas as pd
import plotly.graph_objects as go
from datetime import datetime

def render(api_base: str):
    st.subheader("Bot Deep Dive")
    
    # Bot selector
    try:
        resp = requests.get(f"{api_base}/bots", timeout=5)
        bots = resp.json()
    except Exception as e:
        st.error(f"Failed to fetch bots: {e}")
        return
    
    base_bots = sorted(set(data['bot'] for data in bots.values()))
    selected_bot = st.selectbox("Select Bot", base_bots)
    
    # Timeframe selector
    timeframes = ["1h", "4h", "12h"]
    selected_tf = st.selectbox("Timeframe", timeframes)
    
    # Fetch bot detail
    try:
        resp = requests.get(f"{api_base}/bots/{selected_bot}", params={"timeframe": selected_tf}, timeout=5)
        detail = resp.json()
    except Exception as e:
        st.error(f"Failed to fetch bot detail: {e}")
        return
    
    metrics = detail.get('metrics', {})
    
    # Top metrics
    col1, col2, col3, col4, col5 = st.columns(5)
    with col1:
        st.metric("Equity", f"${metrics.get('equity', 0):,.2f}", f"{metrics.get('pnl', 0):+,.2f}")
    with col2:
        st.metric("Open Positions", metrics.get('open_positions', 0))
    with col3:
        st.metric("Closed Trades", metrics.get('closed_trades', 0))
    with col4:
        wr = metrics.get('win_rate')
        st.metric("Win Rate", f"{wr*100:.1f}%" if wr else "—")
    with col5:
        st.metric("Scans", metrics.get('scans', 0))
    
    st.markdown("---")
    
    # Tabs
    tab1, tab2, tab3, tab4 = st.tabs(["📊 Positions", "📈 Trade History", "💰 P&L Breakdown", "🎛️ Control Comparison"])
    
    with tab1:
        st.subheader("Open Positions")
        positions = detail.get('positions', [])
        if positions:
            df = pd.DataFrame(positions)
            st.dataframe(df, use_container_width=True)
        else:
            st.info("No open positions")
    
    with tab2:
        st.subheader("Recent Closed Trades")
        try:
            resp = requests.get(f"{api_base}/bots/{selected_bot}/trades", 
                              params={"timeframe": selected_tf, "limit": 200}, timeout=5)
            trades = resp.json()
        except Exception as e:
            st.error(f"Failed to fetch trades: {e}")
            trades = []
        
        if trades:
            df = pd.DataFrame(trades)
            # Format for display
            display_df = df[['sym', 'venue', 'pnl', 'reason', 'held_h', 'ts']].copy()
            display_df['pnl'] = display_df['pnl'].apply(lambda x: f"{x:+.4f}")
            st.dataframe(display_df, use_container_width=True)
            
            # P&L distribution chart
            if len(df) > 10:
                fig = go.Figure()
                fig.add_trace(go.Histogram(x=df['pnl'], nbinsx=30, name='PnL'))
                fig.update_layout(title="PnL Distribution", xaxis_title="PnL", yaxis_title="Count", height=300)
                st.plotly_chart(fig, use_container_width=True)
        else:
            st.info("No trades yet")
    
    with tab3:
        st.subheader("P&L Breakdown")
        try:
            resp = requests.get(f"{api_base}/bots/{selected_bot}/pnl", 
                              params={"timeframe": selected_tf}, timeout=5)
            pnl_data = resp.json()
        except Exception as e:
            st.error(f"Failed to fetch P&L: {e}")
            pnl_data = {}
        
        if pnl_data:
            col1, col2 = st.columns(2)
            with col1:
                st.metric("Total PnL", f"${pnl_data.get('total_pnl', 0):+.4f}")
                st.metric("Total Fees", f"${pnl_data.get('total_fees', 0):.4f}")
                st.metric("Total Basis", f"${pnl_data.get('total_basis', 0):.4f}")
                st.metric("Total Funding", f"${pnl_data.get('total_funding', 0):.4f}")
            
            with col2:
                st.metric("Closed Trades", pnl_data.get('closed_trades', 0))
                st.metric("Open Positions", pnl_data.get('open_positions', 0))
            
            # By exit reason
            by_reason = pnl_data.get('by_reason', {})
            if by_reason:
                st.subheader("By Exit Reason")
                reason_df = pd.DataFrame([
                    {"Reason": k, "Count": v['count'], "PnL": v['pnl'], "Fees": v['fees'], "Basis": v['basis']}
                    for k, v in by_reason.items()
                ])
                st.dataframe(reason_df, use_container_width=True)
                
                # PnL by reason chart
                fig = go.Figure(data=[
                    go.Bar(name='PnL', x=list(by_reason.keys()), y=[v['pnl'] for v in by_reason.values()]),
                    go.Bar(name='Fees', x=list(by_reason.keys()), y=[-v['fees'] for v in by_reason.values()]),
                ])
                fig.update_layout(barmode='group', title="PnL & Fees by Exit Reason", height=300)
                st.plotly_chart(fig, use_container_width=True)
            
            # By timeframe
            by_tf = pnl_data.get('by_timeframe', {})
            if by_tf:
                st.subheader("By Timeframe")
                tf_df = pd.DataFrame([
                    {"Timeframe": k, "Trades": v['trades'], "PnL": v['pnl'], "Win Rate": f"{v['win_rate']*100:.1f}%"}
                    for k, v in by_tf.items()
                ])
                st.dataframe(tf_df, use_container_width=True)
    
    with tab4:
        st.subheader("Control Twin Comparison")
        try:
            resp = requests.get(f"{api_base}/controls/{selected_bot}", 
                              params={"timeframe": selected_tf}, timeout=5)
            control = resp.json()
        except Exception as e:
            st.error(f"Failed to fetch control: {e}")
            control = {}
        
        if control:
            cm = control.get('metrics', {})
            col1, col2 = st.columns(2)
            with col1:
                st.write("**Real Bot**")
                st.metric("Equity", f"${metrics.get('equity', 0):,.2f}")
                st.metric("PnL", f"{metrics.get('pnl', 0):+.4f}")
                st.metric("Win Rate", f"{wr*100:.1f}%" if (wr := metrics.get('win_rate')) else "—")
            with col2:
                st.write("**Control Twin**")
                st.metric("Equity", f"${cm.get('equity', 0):,.2f}")
                st.metric("PnL", f"{cm.get('pnl', 0):+.4f}")
                st.metric("Win Rate", f"{cm.get('win_rate', 0)*100:.1f}%" if cm.get('win_rate') else "—")
            
            # Control PnL distribution
            dist = control.get('pnl_distribution', {})
            st.write("**Control PnL Distribution**")
            dist_df = pd.DataFrame([{
                "Metric": k, "Value": v
            } for k, v in dist.items()])
            st.dataframe(dist_df, use_container_width=True)
            
            # Beats control check
            real_mean = metrics.get('pnl', 0) / max(metrics.get('closed_trades', 1), 1)
            ctrl_mean = cm.get('pnl', 0) / max(cm.get('closed_trades', 1), 1)
            beats = real_mean > ctrl_mean
            st.metric("Beats Control?", "✅ YES" if beats else "❌ NO", 
                     f"Real: {real_mean:+.4f} vs Control: {ctrl_mean:+.4f}")