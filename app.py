from datetime import datetime, timedelta
import streamlit as st
import requests
import pandas as pd

st.set_page_config(page_title="Institute Research & Citation Tracker", layout="wide")
st.title("Institute Research Output & Citation Tracker")

# -----------------------------------
# Config & Secrets
# -----------------------------------
SCITE_API_KEY = st.secrets.get("SCITE_API_KEY", "")
if not SCITE_API_KEY:
    SCITE_API_KEY = st.sidebar.text_input(
        "Scite AI API Key",
        type="password",
        help="Add SCITE_API_KEY in Streamlit Cloud Secrets to hide this box."
    )

OPENALEX_BASE = "https://api.openalex.org"
SCITE_TALLIES_URL = "https://api.scite.ai/tallies"
SCITE_CITING_URL = "https://api.scite.ai/api_partner/citations/citing"


# -----------------------------------
# Helper Functions
# -----------------------------------
def search_institutions(query):
    url = f"{OPENALEX_BASE}/institutions"
    params = {"search": query, "per-page": 10}
    r = requests.get(url, params=params, timeout=20)
    r.raise_for_status()
    return r.json().get("results", [])


def get_institution_overview(inst_id):
    short_id = inst_id.split("/")[-1]
    url = f"{OPENALEX_BASE}/institutions/{short_id}"
    r = requests.get(url, timeout=20)
    r.raise_for_status()
    return r.json()


def get_recent_works(inst_id, years_back=2, max_works=1000):
    short_id = inst_id.split("/")[-1]
    cutoff_date = (datetime.now() - timedelta(days=365 * years_back)).strftime("%Y-%m-%d")
    url = f"{OPENALEX_BASE}/works"
    all_works = []
    cursor = "*"

    while cursor and len(all_works) < max_works:
        params = {
            "filter": (
                f"authorships.institutions.id:{short_id},"
                f"from_publication_date:{cutoff_date},"
                f"cited_by_count:>0"
            ),
            "sort": "cited_by_count:desc",
            "per-page": 200,
            "cursor": cursor,
        }
        r = requests.get(url, params=params, timeout=30)
        if r.status_code != 200:
            break
        data = r.json()
        results = data.get("results", [])
        if not results:
            break
        all_works.extend(results)
        cursor = data.get("meta", {}).get("next_cursor")

    return all_works[:max_works]


def get_scite_tallies(dois, api_key):
    if not dois:
        return {"supporting": 0, "mentioning": 0, "contradicting": 0}
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    totals = {"supporting": 0, "mentioning": 0, "contradicting": 0}
    # Scite's /tallies/aggregate accepts up to 100 DOIs per request
    for i in range(0, len(dois), 100):
        batch = dois[i:i + 100]
        try:
            r = requests.post(
                "https://api.scite.ai/tallies/aggregate",
                headers=headers,
                json=batch,
                timeout=30,
            )
            if r.status_code == 200:
                data = r.json()
                totals["supporting"] += data.get("supporting", 0)
                totals["mentioning"] += data.get("mentioning", 0)
                totals["contradicting"] += data.get("contradicting", 0)
            else:
                st.warning(f"Scite API returned status {r.status_code}: {r.text}")
        except Exception as e:
            st.warning(f"Scite API error: {e}")

    return totals


def estimate_self_vs_external(works, inst_id, inst_name):
    short_id = inst_id.split("/")[-1]
    self_cites = 0
    external_cites = 0
    papers_checked = 0

    progress_bar = st.progress(0, text="Checking citing papers...")
    total = len(works)

    for idx, work in enumerate(works):
        work_id = work.get("id", "").split("/")[-1]
        if not work_id:
            continue

        url = f"{OPENALEX_BASE}/works"
        params = {"filter": f"cites:{work_id}", "per-page": 200}
        try:
            r = requests.get(url, params=params, timeout=20)
            if r.status_code == 200:
                citing_works = r.json().get("results", [])
                for cw in citing_works:
                    matched_self = False
                    for auth in cw.get("authorships", []):
                        for inst in auth.get("institutions", []):
                            cid = (inst.get("id") or "").split("/")[-1]
                            cname = (inst.get("display_name") or "").lower()
                            if cid == short_id or (inst_name.lower() in cname and inst_name):
                                matched_self = True
                                break
                        if matched_self:
                            break
                    if matched_self:
                        self_cites += 1
                    else:
                        external_cites += 1
                papers_checked += 1
        except Exception:
            pass

        if total > 0:
            progress_bar.progress(
                (idx + 1) / total,
                text=f"Checking citing papers: {idx + 1} of {total} cited papers processed..."
            )

    progress_bar.empty()
    return self_cites, external_cites, papers_checked


# -----------------------------------
# UI Flow
# -----------------------------------
query = st.text_input(
    "Enter Institute Name (Academic, Corporate, Govt, Research Lab)",
    placeholder="e.g., IIT Delhi, Microsoft Research, ISRO, Max Planck..."
)

if query:
    with st.spinner("Searching institutes..."):
        results = search_institutions(query)

    if not results:
        st.warning("No matching institute found. Try a broader name.")
        st.stop()

    options = {
        f"{r['display_name']} ({r.get('country_code', 'N/A')} | {r.get('type', 'unknown')})": r
        for r in results
    }
    selected_label = st.selectbox("Select the exact institute:", list(options.keys()))
    selected = options[selected_label]
    inst_id = selected["id"]
    inst_name = selected["display_name"]

    if st.button("Analyze Institute", type="primary"):
        with st.spinner("Fetching research output & citations..."):
            overview = get_institution_overview(inst_id)
            works = get_recent_works(inst_id, max_works=50)

        # KPI Cards
        total_works = overview.get("works_count", 0)
        total_cites = overview.get("cited_by_count", 0)

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Total Research Output", f"{total_works:,}")
        c2.metric("Total Citations", f"{total_cites:,}")
        c3.metric("Institute Type", str(overview.get("type", "N/A")).title())
        c4.metric("Country", overview.get("country_code", "N/A"))

        # Year-wise Research Output & Citations
        counts_by_year = overview.get("counts_by_year", [])
        if counts_by_year:
            st.subheader("Year-wise Research Output & Citations")
            df_year = pd.DataFrame(counts_by_year).sort_values("year")
            df_year = df_year.rename(
                columns={"year": "Year", "works_count": "Publications", "cited_by_count": "Citations"}
            )
            col_a, col_b = st.columns(2)
            with col_a:
                st.write("**Publications per Year**")
                st.bar_chart(df_year.set_index("Year")["Publications"])
            with col_b:
                st.write("**Citations per Year**")
                st.line_chart(df_year.set_index("Year")["Citations"])

            with st.expander("View Year-wise Data Table"):
                st.dataframe(df_year, use_container_width=True)

        # Self-Citations vs External Citations (Sampled from top papers)
        st.subheader("Self-Citations vs. Other Researchers (Last 2 Years)")

        st.info(
            f"**How to read these numbers:** This analysis scans the papers published by "
            f"**{inst_name}** in the **last 2 years** that have received at least 1 citation "
            f"({len(works):,} papers found, up to the 1,000-paper limit). For each paper, we "
            f"inspect its citing papers (up to 200 per paper) and check whether any author on the "
            f"citing paper is also affiliated with **{inst_name}**:\n\n"
            f"- **Institutional Self-Citation:** At least one author on the citing paper belongs to **{inst_name}**.\n"
            f"- **Other Researchers (External):** None of the authors on the citing paper belong to **{inst_name}**."
        )

        self_cites, ext_cites, papers_checked = estimate_self_vs_external(works, inst_id, inst_name)
        total_citing = self_cites + ext_cites

        if total_citing > 0:
            s_pct = round((self_cites / total_citing) * 100, 1)
            e_pct = round((ext_cites / total_citing) * 100, 1)

            sc1, sc2, sc3, sc4 = st.columns(4)
            sc1.metric("Self-Citations", f"{self_cites:,}", f"{s_pct}%")
            sc2.metric("Other Researchers", f"{ext_cites:,}", f"{e_pct}%")
            sc3.metric("Total Citing Papers Checked", f"{total_citing:,}")
            sc4.metric("Recent Papers Analyzed", f"{papers_checked:,}")

            df_split = pd.DataFrame({
                "Type": ["Self-Citations (Same Institute)", "Other Researchers"],
                "Count": [self_cites, ext_cites],
            }).set_index("Type")
            st.bar_chart(df_split)
        else:
            st.info("No citing papers were found for this institute's publications in the last 2 years.")
        # Scite AI Smart Citations
        st.subheader("Scite AI Smart Citations (Top 50 Papers with DOIs)")
        dois = [
            w["doi"].replace("https://doi.org/", "").strip().lower()
            for w in works
            if w.get("doi")
        ]
        if SCITE_API_KEY and dois:
            with st.spinner("Fetching Smart Citations from Scite AI..."):
                tallies = get_scite_tallies(dois, SCITE_API_KEY)
            if tallies:
                supporting = sum(v.get("supporting", 0) for v in tallies.values() if isinstance(v, dict))
                contradicting = sum(v.get("contradicting", 0) for v in tallies.values() if isinstance(v, dict))
                mentioning = sum(v.get("mentioning", 0) for v in tallies.values() if isinstance(v, dict))

                m1, m2, m3 = st.columns(3)
                m1.metric("Supporting", f"{supporting:,}")
                m2.metric("Mentioning", f"{mentioning:,}")
                m3.metric("Contradicting", f"{contradicting:,}")
            else:
                st.warning("Scite AI did not return tallies. Please double-check your API key.")
        elif not SCITE_API_KEY:
            st.info("Add your Scite AI API key in the sidebar (or Streamlit Secrets) to load Smart Citations.")
