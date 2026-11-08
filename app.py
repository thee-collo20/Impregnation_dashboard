from collections import deque
from datetime import datetime
import time

import streamlit as st

from Logic import alarms, motors, ovens, sensors

try:
    from modbus_client import FactoryPLC
except ImportError:
    FactoryPLC = None


POLL_INTERVAL_SECONDS = 2
CHART_REFRESH_SECONDS = 10
MAX_CHART_SAMPLES = 120
MAX_READ_ATTEMPTS = 3
RETRY_BASE_SECONDS = 0.25

st.set_page_config(
    page_title="BIASHARA MASTERS IMPREGNATION LINE MONITOR",
    layout="wide",
)
st.markdown(
    """
    <style>
    .stApp { background: #f5f7fa; }
    h1, h2, h3 { color: #0d47a1 !important; font-family: monospace; }
    div[data-testid="stMetric"] { background: white; border-radius: 12px;
        border-left: 4px solid #0d47a1; box-shadow: 0 2px 8px rgba(0,0,0,0.06); }
    </style>
    """,
    unsafe_allow_html=True,
)


def get_chart_history():
    """Return this user's bounded chart history, creating it if needed."""
    history = st.session_state.get("ticks")
    if not isinstance(history, deque):
        history = deque(history or (), maxlen=MAX_CHART_SAMPLES)
        st.session_state.ticks = history
    return history


@st.cache_data(ttl=POLL_INTERVAL_SECONDS, show_spinner=False)
def read_plc_snapshot():
    """Read one PLC snapshot, retrying transient failures with bounded backoff."""
    if FactoryPLC is None:
        return None, "pymodbus is unavailable", datetime.now()

    last_error = "PLC read failed"
    for attempt in range(MAX_READ_ATTEMPTS):
        plc = FactoryPLC()
        try:
            if not plc.connect():
                raise ConnectionError("PLC connection failed")
            snapshot = plc.read_all()
            return snapshot, None, datetime.now()
        except Exception as exc:
            last_error = str(exc)
        finally:
            try:
                plc.close()
            except Exception:
                pass
        if attempt + 1 < MAX_READ_ATTEMPTS:
            time.sleep(RETRY_BASE_SECONDS * (2**attempt))

    return None, last_error, datetime.now()


def render_dashboard():
    # The live fragment updates values frequently, while the separate chart
    # fragment only rebuilds the visualization every CHART_REFRESH_SECONDS.
    history = get_chart_history()
    snapshot, read_error, snapshot_time = read_plc_snapshot()
    now = datetime.now()
    st.markdown("BIASHARA MASTERS SAWMILL")

    if snapshot is None:
        st.session_state.plc_failures = st.session_state.get("plc_failures", 0) + 1
        last_success = st.session_state.get("last_plc_success")
        last_success_text = (
            f" | Last successful poll: {last_success:%Y-%m-%d %H:%M:%S}"
            if last_success
            else ""
        )
        st.error(f"PLC OFFLINE — live values unavailable. {read_error}")
        st.caption(
            f"SERVER 192.168.1.88:502 | {now:%Y-%m-%d %H:%M:%S} | "
            f"Health: OFFLINE | Consecutive failed polls: {st.session_state.plc_failures}"
            f"{last_success_text}"
        )
        st.info("No simulated readings are shown while the PLC is unavailable.")
        st.markdown("BIASHARA MASTERS CONTROL v1.0.0 | a product of KUTSWAINC.")
        return

    st.session_state.plc_failures = 0
    st.session_state.last_plc_success = now
    st.caption(
        f"SERVER 192.168.1.88:502 | {now:%Y-%m-%d %H:%M:%S} | "
        f"Health: CONNECTED | Poll interval: {POLL_INTERVAL_SECONDS}s"
    )

    oven_data = ovens.process_ovens(snapshot["holding"])
    motor_data = motors.process_motors(snapshot["coils"], snapshot["holding"])
    sensor_data = sensors.process_sensors(snapshot["descrete"], snapshot["input_regs"])
    alert_list = alarms.evaluate_alarms(oven_data, motor_data, sensor_data)

    # read_plc_snapshot is cached, so only append once for each newly-read
    # snapshot rather than duplicating the same cached values on every rerun.
    if st.session_state.get("last_chart_snapshot_time") != snapshot_time:
        history.append(
            {
                f"Oven-{i + 1}": oven_data[f"oven{i + 1}"]["actual"]
                for i in range(6)
            }
        )
        st.session_state.last_chart_snapshot_time = snapshot_time

    cols = st.columns(3)
    for i in range(6):
        oven = oven_data[f"oven{i + 1}"]
        cols[i % 3].metric(
            f"Oven-{i + 1} {oven['status']}",
            f"{oven['actual']} Celsius",
            f"{oven['delta']:+.1f} Celsius vs {oven['setpoint']} Celsius",
        )

    _, state_col = st.columns([2, 1])
    with state_col:
        st.markdown("### SYSTEM STATE")
        st.write(f"FEED RATE: {sensor_data.get('resin_weight', 0)} kg/hr")
        st.write(
            f"MAIN DRIVE: {'RUNNING' if motor_data.get('main_drive', {}).get('run') else 'STOPPED'}"
        )
        st.write(f"E-STOP OK: {sensor_data.get('e_stop_ok')}")
        st.markdown("### ALERTS")
        for alert in alert_list:
            if alert["level"] == "CRIT":
                st.error(alert["msg"])
            else:
                st.warning(alert["msg"])

    st.markdown("BIASHARA MASTERS CONTROL v1.0.0 | a product of KUTSWAINC.")


def render_temperature_chart():
    history = get_chart_history()
    st.subheader("Temperature trend — recent PLC polls")
    if not history:
        st.info("Waiting for the first PLC snapshot.")
        return

    chart_data = {
        f"Oven-{i + 1}": [sample[f"Oven-{i + 1}"] for sample in history]
        for i in range(6)
    }
    st.line_chart(chart_data, height=300)


if hasattr(st, "fragment"):
    @st.fragment(run_every=POLL_INTERVAL_SECONDS)
    def live_dashboard():
        render_dashboard()

    @st.fragment(run_every=CHART_REFRESH_SECONDS)
    def temperature_chart():
        render_temperature_chart()

    live_dashboard()
    temperature_chart()
else:
    # Older Streamlit versions render once; avoid a blocking sleep/rerun loop.
    render_dashboard()
    render_temperature_chart()
