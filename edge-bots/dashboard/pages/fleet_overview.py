"""Fleet Overview page."""
import streamlit as st
import requests
import pandas as pd
from datetime import datetime

def render(api_base: str):
    # Fetch fleet summary
    try:
        resp = requests.get(f"{api_base}/fleet/summary", timeout=5)
        fleet = resp.json()
    except Exception as e:
        st.error(f"Failed to fetch fleet data: {e}")
        return

    # Top metrics row
    col1, col2, col3, col4, col5 = st.columns(5)
    with col1:
        st.metric("Total Equity", f"${fleet['total_equity']:,.2f}", f"{fleet['total_pnl']:+,.2f}")
    with col2:
        st.metric("Open Positions", fleet['total_open_positions'])
    with col3:
        st.metric("Closed Trades", fleet['total_closed_trades'])
    with col4:
        st.metric("Bots Healthy", f"{fleet['bots_healthy']}/{fleet['bots_total']}")
    with col5:
        status_color = "🟢" if fleet['bots_healthy'] == fleet['bots_total'] else "🟡"
        st.metric("Status", f"{status_color} {'All Healthy' if fleet['bots_healthy'] == fleet['bots_total'] else 'Degraded'}")

    st.markdown("---")

    # Bot health cards
    st.subheader("Bot Health")
    try:
        resp = requests.get(f"{api_base}/bots", timeout=5)
        bots = resp.json()
    except Exception as e:
        st.error(f"Failed to fetch bots: {e}")
        return

    # Group by base bot name
    bot_groups = {}
    for key, data in bots.items():
        base = data['bot']
        if base not in bot_groups:
            bot_groups[base] = []
        bot_groups[base].append(data)

    for base_bot, timeframes in bot_groups.items():
        with st.expander(f"🤖 {base_bot.upper()}", expanded=True):
            cols = st.columns(len(timeframes))
            for i, tf_data in enumerate(timeframes):
                with cols[i]:
                    tf = tf_data['timeframe']
                    equity = tf_data['equity']
                    pnl = tf_data['pnl']
                    open_pos = tf_data['open_positions']
                    closed = tf_data['closed_trades']
                    win_rate = tf_data['win_rate']
                    
                    st.metric(f"{tf} Equity", f"${equity:,.2f}", f"{pnl:+,.2f}")
                    st.write(f"Open: {open_pos} | Closed: {closed}")
                    if win_rate is not None:
                        st.write(f"Win Rate: {win_rate*100:.1f}%")
                    else:
                        st.write("Win Rate: —")

    st.markdown("---")

    # Gate verdicts
    st.subheader("🎓 Gate Verdicts")
    try:
        resp = requests.get(f"{api_base}/gate", timeout=5)
        gate = resp.json()
    except Exception as e:
        st.error(f"Failed to fetch gate: {e}")
        gate = {"verdicts": {}}

    verdicts = gate.get("verdicts", {})
    if verdicts:
        cols = st.columns(len(verdicts))
        for i, (bot, detail) in enumerate(verdicts.items()):
            with cols[i]:
                verdict = detail.get('verdict', 'UNKNOWN')
                badge_class = {
                    'GRADUATE': 'verdict-graduate',
                    'PROMISING': 'verdict-promising',
                    'NULL': 'verdict-null',
                    'ACCUMULATING': 'verdict-accumulating',
                }.get(verdict, 'verdict-null')
                
                st.markdown(f"""
                <div class="metric-card" style="text-align: center;">
                    <div style="font-size: 0.75rem; color: #6b7280;">{bot.upper()}</div>
                    <div class="metric-value">{detail.get('n', 0)} trades</div>
                    <div style="margin-top: 0.5rem;">
                        <span style="padding: 0.25rem 0.75rem; border-radius: 9999px; font-size: 0.75rem; font-weight: 600; background: {'#dcfce7' if verdict=='GRADUATE' else '#fef9c3' if verdict=='PROMISING' else '#fee2e2' if verdict in ['NULL', 'NULL(≤control)'] else '#dbeafe'}; color: {'#166534' if verdict=='GRADUATE' else '#854d0e' if verdict=='PROMISING' else '#991b1b' if verdict in ['NULL', 'NULL(≤control)'] else '#1e40af'};">
                            {verdict}
                        </span>
                    </div>
                    <div style="font-size: 0.7rem; color: #6b7280; margin-top: 0.25rem;">
                        {'Beats control' if detail.get('beats_ctrl') else '≤ control'}
                    </div>
                </div>
                """, unsafe_allow_html=True)
    else:
        st.info("No gate data available")

    # Auto-refresh
    st.markdown("---")
    st.caption(f"Last updated: {datetime.now().strftime('%H:%M:%S')} • Auto-refresh every 30s")
    
    # Add auto-refresh
    st.markdown("""
    <script>
        setTimeout(function() {
            window.location.reload();
        }, 30000);
    </script>
    """, unsafe_allow_html=True)