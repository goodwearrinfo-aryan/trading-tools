"""Streamlit frontend entry point."""
import streamlit as st

st.set_page_config(
    page_title="Edge-Bots Dashboard",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Custom CSS
st.markdown("""
<style>
    .main-header {
        font-size: 2rem;
        font-weight: 700;
        color: #1f2937;
        margin-bottom: 0.5rem;
    }
    .metric-card {
        background: #f9fafb;
        border-radius: 8px;
        padding: 1rem;
        border: 1px solid #e5e7eb;
    }
    .metric-value {
        font-size: 1.5rem;
        font-weight: 700;
    }
    .metric-label {
        font-size: 0.875rem;
        color: #6b7280;
    }
    .verdict-graduate { background: #dcfce7; color: #166534; }
    .verdict-promising { background: #fef9c3; color: #854d0e; }
    .verdict-null { background: #fee2e2; color: #991b1b; }
    .verdict-accumulating { background: #dbeafe; color: #1e40af; }
    .stDataFrame { font-size: 0.875rem; }
</style>
""", unsafe_allow_html=True)

# Sidebar navigation
st.sidebar.title("📊 Edge-Bots Dashboard")
page = st.sidebar.radio(
    "Navigate",
    ["Fleet Overview", "Bot Deep Dive", "Signal Bus", "Gate Analytics", "Multi-Timeframe", "Profit Monitor"],
)

# API base URL
API_BASE = "http://localhost:8081/api"

if page == "Fleet Overview":
    st.markdown('<div class="main-header">Fleet Overview</div>', unsafe_allow_html=True)
    # Import and run fleet overview page
    import pages.fleet_overview as fleet_overview
    fleet_overview.render(API_BASE)

elif page == "Bot Deep Dive":
    st.markdown('<div class="main-header">Bot Deep Dive</div>', unsafe_allow_html=True)
    import pages.bot_deep_dive as bot_deep_dive
    bot_deep_dive.render(API_BASE)

elif page == "Signal Bus":
    st.markdown('<div class="main-header">Signal Bus</div>', unsafe_allow_html=True)
    import pages.signal_bus as signal_bus
    signal_bus.render(API_BASE)

elif page == "Gate Analytics":
    st.markdown('<div class="main-header">Gate Analytics</div>', unsafe_allow_html=True)
    import pages.gate_analytics as gate_analytics
    gate_analytics.render(API_BASE)

elif page == "Multi-Timeframe":
    st.markdown('<div class="main-header">Multi-Timeframe Analysis</div>', unsafe_allow_html=True)
    import pages.multi_timeframe as multi_timeframe
    multi_timeframe.render(API_BASE)

elif page == "Profit Monitor":
    st.markdown('<div class="main-header">Profit Monitor</div>', unsafe_allow_html=True)
    import pages.profit_monitor_page as profit_monitor_page
    profit_monitor_page.render(API_BASE)

# Footer
st.sidebar.markdown("---")
st.sidebar.caption("Edge-Bots Fleet • Paper Trading • Keyless")