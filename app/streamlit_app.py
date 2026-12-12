"""Démo MaintenAI : surveillance d'une pompe + assistant IA.

Lancement :
    streamlit run app/streamlit_app.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import matplotlib.pyplot as plt
import streamlit as st

from maintenai.anomaly.data import list_experiments, load_file
import pandas as pd

from maintenai.anomaly.model import METHODS, SENSITIVITY, AnomalyDetector
from maintenai.anomaly.monitor import describe_alert, find_alerts
from maintenai.config import SENSOR_LABELS

SENSITIVITY_LABELS = {
    "sensible": "Sensible (rate le moins de pannes)",
    "equilibre": "Équilibrée (recommandé)",
    "precis": "Précise (presque aucune fausse alerte)",
}

METHOD_LABELS = {
    "mahalanobis": "Mahalanobis (recommandé)",
    "pca": "PCA",
    "autoencoder": "Autoencodeur (réseau de neurones)",
    "iforest": "Isolation Forest",
}

st.set_page_config(page_title="MaintenAI", page_icon="🔧", layout="wide")
st.title("🔧 MaintenAI")
st.caption("Copilote IA pour les techniciens de maintenance · démo sur le jeu de données SKAB")

tab_monitor, tab_assistant = st.tabs(["📈 Surveillance machine", "💬 Assistant IA"])


@st.cache_data
def run_detection(path: str, train_rows: int, method: str, sensitivity: str):
    df = load_file(Path(path))
    model = AnomalyDetector(method=method, sensitivity=sensitivity).fit(df.iloc[:train_rows])
    df = df.assign(score=model.score(df), alert=model.predict(df))
    df.loc[df.index[:train_rows], "alert"] = 0  # période d'apprentissage : pas d'alerte
    return df, model.threshold, find_alerts(model, df, skip=train_rows)


with tab_monitor:
    try:
        experiments = list_experiments()
    except FileNotFoundError as exc:
        st.error(str(exc))
        st.stop()

    col1, col2, col3, col4 = st.columns(4)
    group = col1.selectbox("Groupe d'expériences", list(experiments))
    path = col2.selectbox("Expérience", experiments[group], format_func=lambda p: p.name)
    method = col3.selectbox("Méthode", METHODS, format_func=METHOD_LABELS.get)
    sensitivity = col4.selectbox("Sensibilité", list(SENSITIVITY), index=1,
                                 format_func=SENSITIVITY_LABELS.get)
    train_rows = 400

    df, threshold, alerts = run_detection(str(path), train_rows, method, sensitivity)
    test = df.iloc[train_rows:]

    m1, m2, m3 = st.columns(3)
    m1.metric("Secondes surveillées", len(test))
    m2.metric("Alertes", len(alerts))
    m3.metric("Secondes en anomalie (étiquettes)", int(test["anomaly"].sum()))

    if alerts:
        for a in alerts:
            causes = ", ".join(f"**{s['label']}** ({s['share']:.0%})" for s in a["top_sensors"])
            st.error(f"⚠️ Anomalie de {pd.Timestamp(a['start']):%H:%M:%S} à "
                     f"{pd.Timestamp(a['end']):%H:%M:%S} ({a['duration_s']} s) · gravité "
                     f"×{a['severity']} · capteurs en cause : {causes}")
    else:
        st.success("✅ Aucun comportement anormal détecté")

    sensors = st.multiselect(
        "Capteurs affichés", list(SENSOR_LABELS),
        default=["Accelerometer1RMS", "Pressure", "Current", "Volume Flow RateRMS"],
        format_func=SENSOR_LABELS.get,
    )
    fig, axes = plt.subplots(len(sensors) + 1, 1, figsize=(12, 2 * (len(sensors) + 1)), sharex=True)
    axes = list(axes) if len(sensors) else [axes]
    for ax, col in zip(axes, sensors):
        ax.plot(df.index, df[col], lw=0.8, color="#1f4e78")
        ax.fill_between(df.index, df[col].min(), df[col].max(), where=df["anomaly"] == 1,
                        color="#e07a2e", alpha=0.25, label="anomalie réelle")
        ax.set_ylabel(SENSOR_LABELS[col], fontsize=8)
    ax = axes[-1]
    ax.plot(df.index, df["score"], lw=0.8, color="#333333", label="score d'anomalie")
    ax.axhline(threshold, color="#c0392b", ls="--", lw=1, label="seuil d'alerte")
    ax.axvline(df.index[train_rows], color="grey", ls=":", lw=1, label="fin de l'apprentissage")
    ax.legend(loc="upper left", fontsize=7)
    ax.set_ylabel("Score", fontsize=8)
    fig.tight_layout()
    st.pyplot(fig)
    st.caption("Zones orange : anomalies réelles étiquetées. Le modèle apprend sur les 400 "
               "premières secondes (fonctionnement normal) puis surveille la suite.")

    if alerts:
        st.session_state["alert_context"] = (
            f"Machine : pompe à eau centrifuge (expérience {group}/{path.name}). "
            + describe_alert(alerts[-1])
        )

with tab_assistant:
    st.write("Posez une question : l'assistant répond à partir des manuels indexés et cite ses sources.")
    try:
        from maintenai.assistant.ollama_client import OllamaError
        from maintenai.assistant.rag import Index, answer
        index = Index.load()
    except FileNotFoundError as exc:
        st.info(f"{exc}\n\nAjoutez des PDF dans `data/manuals/` puis lancez l'indexation.")
        st.stop()

    context = st.session_state.get("alert_context")
    use_alert = bool(context) and st.checkbox("Inclure la dernière alerte machine", value=True)
    if "history" not in st.session_state:
        st.session_state.history = []
    for role, text in st.session_state.history:
        st.chat_message(role).write(text)

    if question := st.chat_input("Ex. : La pompe vibre anormalement, que dois-je vérifier ?"):
        st.chat_message("user").write(question)
        try:
            with st.spinner("Recherche dans les manuels…"):
                reply, hits = answer(question, index, context if use_alert else None)
            sources = ", ".join(f"{h['source']} p.{h['page']}" for h in hits)
            reply = f"{reply}\n\n*Sources : {sources}*"
        except OllamaError as exc:
            reply = f"❌ {exc}"
        st.chat_message("assistant").write(reply)
        st.session_state.history += [("user", question), ("assistant", reply)]
