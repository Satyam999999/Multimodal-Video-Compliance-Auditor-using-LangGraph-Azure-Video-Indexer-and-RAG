import uuid
import json
import requests
import streamlit as st
from dotenv import load_dotenv

load_dotenv(override=True)


def call_api(video_url: str, api_url: str = "http://127.0.0.1:8000/audit") -> dict:
    """Try posting the audit request to a running API server."""
    resp = requests.post(api_url, json={"video_url": video_url}, timeout=120)
    resp.raise_for_status()
    return resp.json()


def run_local_invoke(video_url: str) -> dict:
    """Fallback: import the LangGraph app and invoke the workflow directly.

    This requires the same environment variables the workflow expects (Azure keys, etc.).
    """
    from backend.src.graph.workflow import app as compliance_graph

    initial_inputs = {
        "video_url": video_url,
        "video_id": f"vid_{str(uuid.uuid4())[:8]}",
        "compliance_results": [],
        "errors": [],
    }

    return compliance_graph.invoke(initial_inputs)


def normalize_result(result: dict) -> dict:
    """Normalize keys between API response and direct invoke output."""
    out = {}
    # API returns `status` and `final_report`; graph invoke may use `final_status`/`final_report`
    out["status"] = result.get("status") or result.get("final_status")
    out["final_report"] = result.get("final_report") or result.get("final_report")
    out["compliance_results"] = result.get("compliance_results") or result.get("compliance_results", [])
    out.update(result)
    return out


def main():
    st.title("Brand Guardian AI — Compliance Audit")

    st.markdown("Paste a YouTube video link below and click **Run Audit**.")

    video_url = st.text_input("YouTube video URL", value="")

    if st.button("Run Audit"):
        if not video_url:
            st.warning("Please enter a YouTube URL.")
            st.stop()

        with st.spinner("Running audit — this may take a while..."):
            result = None
            used = "api"
            try:
                result = call_api(video_url)
            except Exception as e:
                st.info(f"API call failed, trying local invoke: {e}")
                try:
                    result = run_local_invoke(video_url)
                    used = "local"
                except Exception as e2:
                    st.error("Audit failed. See error below.")
                    st.exception(e2)

        if result:
            res = normalize_result(result)

            st.subheader("Summary")
            st.write(res.get("final_report") or "No summary returned.")

            st.subheader("Status")
            st.write(res.get("status") or "UNKNOWN")

            st.subheader("Violations")
            issues = res.get("compliance_results") or []
            if issues:
                for i in issues:
                    sev = i.get("severity")
                    cat = i.get("category")
                    desc = i.get("description")
                    st.markdown(f"- **{sev}** — **{cat}**: {desc}")
            else:
                st.write("No violations found.")

            st.subheader("Raw Output")
            st.json(result)

            st.success(f"Audit complete ({used}).")


if __name__ == "__main__":
    main()
