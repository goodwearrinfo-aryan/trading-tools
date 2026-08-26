"""Gate Analytics page."""
import streamlit as st
import requests
import pandas as pd
import plotly.graph_objects as go

def render(api_base: str):
    st.subheader("🎓 Gate Analytics")
    
    # Fetch gate detail
    try:
        resp = requests.get(f"{api_base}/gate", timeout=5)
        gate = resp.json()
    except Exception as e:
        st.error(f"Failed to fetch gate: {e}")
        return
    
    detail = gate.get('verdicts', {})
    
    # Summary table
    st.subheader("Current Verdicts")
    if detail:
        rows = []
        for bot, d in detail.items():
            rows.append({
                "Bot": bot,
                "Verdict": d.get('verdict', 'UNKNOWN'),
                "Trades": d.get('n', 0),
                "Mean PnL": f"{d.get('mean_pnl', 0):+.4f}" if d.get('mean_pnl') else "—",
                "CI": f"[{d.get('ci_low', 0):+.4f}, {d.get('ci_high', 0):+.4f}]" if d.get('ci_low') else "—",
                "Sharpe": f"{d.get('sharpe', 0):.3f}" if d.get('sharpe') else "—",
                "DSR": f"{d.get('dsr', 0):.2f}" if d.get('dsr') else "—",
                "Control Mean": f"{d.get('control_mean', 0):+.4f}" if d.get('control_mean') else "—",
                "Beats Ctrl": "✅" if d.get('beats_ctrl', False) else "❌",
            })
        df = pd.DataFrame(rows)
        st.dataframe(df, use_container_width=True)
        
        # Verdict distribution
        verdicts = [d.get('verdict', 'UNKNOWN') for d in detail.values()]
        verdict_counts = pd.Series(verdicts).value_counts()
        fig = go.Figure(data=[go.Pie(labels=verdict_counts.index, values=verdict_counts.values)])
        fig.update_layout(title="Verdict Distribution", height=300)
        st.plotly_chart(fig, use_container_width=True)
    
    st.markdown("---")
    
    # Per-bot detail
    st.subheader("Per-Bot Detail")
    for bot, d in detail.items():
        with st.expander(f"{bot.upper()} — {d.get('verdict', 'UNKNOWN')}", expanded=(d.get('verdict') in ['GRADUATE', 'PROMISING'])):
            col1, col2 = st.columns(2)
            with col1:
                st.metric("Trades (n)", d.get('n', 0))
                st.metric("Mean PnL", f"{d.get('mean_pnl', 0):+.4f}" if d.get('mean_pnl') else "—")
                st.metric("Bootstrap CI", f"[{d.get('ci_low', 0):+.4f}, {d.get('ci_high', 0):+.4f}]" if d.get('ci_low') else "—")
            with col2:
                st.metric("Sharpe", f"{d.get('sharpe', 0):.3f}" if d.get('sharpe') else "—")
                st.metric("DSR", f"{d.get('dsr', 0):.2f}" if d.get('dsr') else "—")
                st.metric("Control Mean", f"{d.get('control_mean', 0):+.4f}" if d.get('control_mean') else "—")
            
            # Control comparison
            cm = d.get('control_mean')
            if cm:
                real_mean = d.get('mean_pnl', 0)
                beats = real_mean > cm
                st.metric("Beats Control", "✅ YES" if beats else "❌ NO", 
                         f"Real: {real_mean:+.4f} vs Ctrl: {cm:+.4f}")
            
            st.caption(d.get('detail', ''))