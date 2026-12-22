from datetime import datetime, timedelta
import streamlit as st
import requests
import pandas as pd

st.set_page_config(page_title="Institute Research & Citation Tracker", layout="wide")
if "inst_id" not in st.session_state:
    st.session_state.inst_id = None
if "inst_name" not in st.session_state:
    st.session_state.inst_name = None
if "works" not in st.session_state:
    st.session_state.works = []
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
    params = {"search": query, "per_page": 10}
    # Pass free OpenAlex API key if you add it to Streamlit Secrets
    if "OPENALEX_API_KEY" in st.secrets:
        params["api_key"] = st.secrets["OPENALEX_API_KEY"]

    r = requests.get("https://api.openalex.org/institutions", params=params, timeout=30)
    if r.status_code != 200:
        st.error(f"OpenAlex API error ({r.status_code}): {r.text}")
        return []
    return r.json().get("results", [])


def get_institution_overview(inst_id):
    short_id = inst_id.split("/")[-1]
    url = f"{OPENALEX_BASE}/institutions/{short_id}"
    r = requests.get(url, timeout=20)
    r.raise_for_status()
    return r.json()


def get_recent_works(inst_id, years_back=2, max_works=1000):
    cutoff_year = datetime.now().year - years_back
    works = []
    page = 1
    while len(works) < max_works:
        params = {
            "filter": f"authorships.institutions.id:{inst_id},publication_year:>{cutoff_year},cited_by_count:>0",
            "sort": "cited_by_count:desc",
            "per_page": 100,
            "page": page,
        }
        if "OPENALEX_API_KEY" in st.secrets:
            params["api_key"] = st.secrets["OPENALEX_API_KEY"]

        r = requests.get("https://api.openalex.org/works", params=params, timeout=30)
        if r.status_code != 200:
            st.warning(f"OpenAlex /works error ({r.status_code}): {r.text}")
            break
        batch = r.json().get("results", [])
        if not batch:
            break
        works.extend(batch)
        page += 1
        if len(batch) < 100:
            break
    return works[:max_works]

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
def get_editorial_notices(dois, api_key):
    """Fetches retraction status and editorial notices from Scite AI POST /papers."""
    if not dois:
        return []
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    notices = []
    # Scite POST /papers accepts up to 500 DOIs per request
    for i in range(0, len(dois), 500):
        batch = dois[i:i + 500]
        try:
            r = requests.post(
                "https://api.scite.ai/papers",
                headers=headers,
                json=batch,
                timeout=30,
            )
            if r.status_code == 200:
                data = r.json()
                papers = data.get("papers", data) if isinstance(data, dict) else data
                for p in papers:
                    if not isinstance(p, dict):
                        continue
                    doi = p.get("doi", "")
                    title = p.get("title", "Untitled")
                    raw_notices = p.get("editorialNotices") or []
                    is_retracted = p.get("retracted", False)

                    if raw_notices:
                        for n in raw_notices:
                            status = n.get("status", "Editorial Notice") if isinstance(n, dict) else str(n)
                            notice_doi = n.get("noticeDoi", "") if isinstance(n, dict) else ""
                            date = n.get("date", "") if isinstance(n, dict) else ""
                            notices.append({
                                "Type": str(status).title(),
                                "Paper Title": title,
                                "Paper DOI": f"https://doi.org/{doi}" if doi else "",
                                "Notice Link": f"https://doi.org/{notice_doi}" if notice_doi else "",
                                "Date": date,
                            })
                    elif is_retracted:
                        notices.append({
                            "Type": "Retracted",
                            "Paper Title": title,
                            "Paper DOI": f"https://doi.org/{doi}" if doi else "",
                            "Notice Link": "",
                            "Date": "",
                        })
            else:
                st.warning(f"Scite /papers returned status {r.status_code}: {r.text}")
        except Exception as e:
            st.warning(f"Scite /papers error: {e}")
    return notices


def get_supporting_contrasting_links(dois, api_key, max_papers=30):
    """Fetches clickable links to supporting and contradicting (contrasted) citing papers via GET /papers/sources/{doi}."""
    if not dois:
        return [], False
    headers = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    links = []
    api_blocked = False

    for doi in dois[:max_papers]:
        try:
            r = requests.get(
                f"https://api.scite.ai/papers/sources/{doi}",
                headers=headers,
                timeout=20,
            )
            if r.status_code in (401, 403):
                api_blocked = True
                break
            if r.status_code != 200:
                continue

            data = r.json()
            # Handle list or dict wrapper cleanly
            items = data if isinstance(data, list) else data.get("citations", data.get("sources", data.get("papers", [])))
            for c in items:
                if not isinstance(c, dict):
                    continue
                ctype = (c.get("type") or c.get("classification") or "").lower()
                if ctype in ("supporting", "contradicting", "contrasting"):
                    source_doi = c.get("source") or c.get("doi") or ""
                    links.append({
                        "Type": "Supporting" if ctype == "supporting" else "Contrasting",
                        "Target Paper": f"https://doi.org/{doi}",
                        "Citing Paper": f"https://doi.org/{source_doi}" if source_doi else "",
                        "Section": (c.get("section") or "N/A").title(),
                        "Scite Report": f"https://scite.ai/reports/{doi}",
                    })
        except Exception:
            continue

    return links, api_blocked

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
            works = get_recent_works(inst_id, max_works=1000)
            st.session_state.inst_id = inst_id
            st.session_state.inst_name = selected_name  # use your existing variable name for the selected institute
            st.session_state.works = works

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
        # Scite AI Smart Citations
        st.subheader("Scite AI Smart Citations (Recent Papers with DOIs)")
        dois = [
            w["doi"].replace("https://doi.org/", "").strip().lower()
            for w in works
            if w.get("doi")
        ]
        if dois:
            with st.spinner(f"Fetching Smart Citations from Scite AI for {len(dois):,} papers..."):
                totals = get_scite_tallies(dois, SCITE_API_KEY)
            m1, m2, m3 = st.columns(3)
            m1.metric("Supporting", f"{totals['supporting']:,}")
            m2.metric("Mentioning", f"{totals['mentioning']:,}")
            m3.metric("Contradicting", f"{totals['contradicting']:,}")
            st.caption(
                "Note: Smart Citations count individual citation statements from full-text articles indexed by Scite AI "
                "(a single citing paper may contain multiple statements, while paywalled citing papers may not be classified). "
                "As a result, this sum will naturally differ from the total citing-paper count shown above."
            )
            st.subheader("Editorial Notices (Retractions, Corrections, Concerns & Errata)")
            with st.spinner("Checking editorial notices via Scite AI..."):
                notices = get_editorial_notices(dois, SCITE_API_KEY)

            if notices:
                df_notices = pd.DataFrame(notices)
                notice_counts = df_notices["Type"].value_counts()
                cols = st.columns(min(len(notice_counts), 4))
                for idx, (ntype, ncount) in enumerate(notice_counts.items()):
                    cols[idx % len(cols)].metric(ntype, f"{ncount:,}")
                st.dataframe(
                    df_notices,
                    use_container_width=True,
                    column_config={
                        "Paper DOI": st.column_config.LinkColumn("Paper Link"),
                        "Notice Link": st.column_config.LinkColumn("Notice Link"),
                    },
                )
            else:
                st.success("No editorial notices (retractions, corrections, concerns, or errata) found for these recent papers.")

            # -----------------------------------
            # Links to Supporting & Contrasting Citations
            # -----------------------------------
            st.subheader("Supporting & Contrasting Citation Links")
            if SCITE_API_KEY:
                with st.spinner("Fetching supporting and contrasting citation links (top 30 papers)..."):
                    sc_links, api_blocked = get_supporting_contrasting_links(dois, SCITE_API_KEY, max_papers=30)

                if sc_links:
                    df_links = pd.DataFrame(sc_links)
                    st.dataframe(
                        df_links,
                        use_container_width=True,
                        column_config={
                            "Target Paper": st.column_config.LinkColumn("Cited Paper"),
                            "Citing Paper": st.column_config.LinkColumn("Citing Paper"),
                            "Scite Report": st.column_config.LinkColumn("Scite Report"),
                        },
                    )
                elif api_blocked:
                    st.info(
                        "Your current Scite API key does not have access to the individual citation graph endpoint. "
                        "You can still inspect each paper's supporting and contrasting citations directly using the Scite Report links below:"
                    )
                    report_df = pd.DataFrame([
                        {"Paper DOI": f"https://doi.org/{d}", "Scite Report": f"https://scite.ai/reports/{d}"}
                        for d in dois[:30]
                    ])
                    st.dataframe(
                        report_df,
                        use_container_width=True,
                        column_config={
                            "Paper DOI": st.column_config.LinkColumn("Paper Link"),
                            "Scite Report": st.column_config.LinkColumn("View on Scite"),
                        },
                    )
                else:
                    st.info("No supporting or contrasting citations found in the top 30 recent papers.")
            else:
                st.info("Add your Scite AI API key in Streamlit Secrets to fetch individual supporting and contrasting citation links.")
        else:
            st.info("No DOIs found in these recent papers to query Scite AI.")
st.divider()
st.subheader("Self-Citations vs. External Citations (Optional)")
st.caption(
    "Checking who cited each paper requires one API call per paper. "
    "Use the slider below to pick a sample size and run this check only when needed."
)

if st.session_state.works:
    total_available = len(st.session_state.works)
    sample_options = [n for n in [50, 100, 200, 500, 1000] if n <= total_available]
    if total_available not in sample_options:
        sample_options.append(total_available)

    sample_size = st.select_slider(
        "Number of recent papers to sample",
        options=sample_options,
        value=sample_options[0],
        key="self_cite_sample_slider",
    )

    if st.button("Analyze Self-Citations (optional)", key="run_self_cite_btn"):
        sample_works = st.session_state.works[:sample_size]
        with st.spinner(
            f"Checking citing papers for {len(sample_works):,} papers (this may take a moment)..."
        ):
            self_cites, ext_cites = estimate_self_vs_external(
                st.session_state.inst_id, sample_works
            )

        total_checked = self_cites + ext_cites
        if total_checked > 0:
            c1, c2, c3 = st.columns(3)
            c1.metric("Self-Citations (Same Institute)", f"{self_cites:,}")
            c2.metric("Other Researchers", f"{ext_cites:,}")
            c3.metric("Self-Citation %", f"{(self_cites / total_checked) * 100:.1f}%")

            df_split = pd.DataFrame({
                "Type": ["Self-Citations (Same Institute)", "Other Researchers"],
                "Count": [self_cites, ext_cites],
            }).set_index("Type")
            st.bar_chart(df_split)
        else:
            st.info("No citing papers were found for the sampled publications.")
        
