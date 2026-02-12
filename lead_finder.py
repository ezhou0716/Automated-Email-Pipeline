import re

import requests

JUNK_PREFIXES = (
    "noreply@", "no-reply@", "info@", "support@", "help@",
    "admin@", "webmaster@", "sales@", "contact@", "hello@",
    "team@", "office@", "mail@", "enquiries@", "billing@",
)


def find_leads(criteria, hunter_api_key, google_search_api_key=None,
               google_search_cx=None, hunter_limit=10,
               google_search_limit=5, max_leads=10):
    """Discover leads based on search criteria.

    Uses three paths depending on available information:
      A) Specific domains → Hunter.io domain search on each
      B) Company names → guess domain → Hunter.io; fallback to Google CSE
      C) General description → Google CSE to find domains → Hunter.io

    Args:
        criteria: dict with roles, companies, company_type, industry, domains, location
        hunter_api_key: Hunter.io API key (required)
        google_search_api_key: Google Custom Search API key (optional)
        google_search_cx: Google Custom Search Engine ID (optional)
        hunter_limit: max results per Hunter.io query
        google_search_limit: max results per Google CSE query
        max_leads: overall cap on returned leads

    Returns:
        list of dicts: [{name, email, company, role}, ...]
    """
    leads = []
    target_roles = [r.lower() for r in criteria.get("roles", [])]
    domains = criteria.get("domains", [])
    companies = criteria.get("companies", [])
    has_google = google_search_api_key and google_search_cx

    if domains:
        # Path A: specific domains provided
        print(f"  Searching {len(domains)} domain(s) via Hunter.io...")
        for domain in domains:
            results = _hunter_domain_search(domain, hunter_api_key, hunter_limit)
            leads.extend(results)
    elif companies:
        # Path B: company names provided
        print(f"  Looking up {len(companies)} company domain(s)...")
        for company in companies:
            domain = _guess_domain(company)
            results = _hunter_domain_search(domain, hunter_api_key, hunter_limit)
            if results:
                leads.extend(results)
            elif has_google:
                print(f"    No Hunter.io results for {domain}, trying Google search...")
                real_domain = _google_find_domain(company, google_search_api_key,
                                                  google_search_cx)
                if real_domain:
                    results = _hunter_domain_search(real_domain, hunter_api_key,
                                                   hunter_limit)
                    leads.extend(results)
    else:
        # Path C: general description — use Google CSE to discover companies
        if has_google:
            query = _build_search_query(criteria)
            print(f"  Searching Google for: {query}")
            discovered_domains = _google_discover_domains(
                query, google_search_api_key, google_search_cx, google_search_limit
            )
            print(f"  Found {len(discovered_domains)} domain(s), searching Hunter.io...")
            for domain in discovered_domains:
                results = _hunter_domain_search(domain, hunter_api_key, hunter_limit)
                leads.extend(results)

            # Fallback: scrape emails from search snippets
            if not leads:
                print("  No Hunter.io results. Trying email scraping from search results...")
                leads.extend(_google_scrape_emails(
                    query, google_search_api_key, google_search_cx, google_search_limit
                ))
        else:
            print("  No domains, companies, or Google Search API configured.")
            print("  Please provide more specific criteria or set up Google Custom Search.")
            return []

    # Filter by target roles
    if target_roles:
        leads = _filter_by_roles(leads, target_roles)

    # Remove junk emails
    leads = [l for l in leads if not l["email"].lower().startswith(JUNK_PREFIXES)]

    # Deduplicate by email
    seen = set()
    unique = []
    for lead in leads:
        if lead["email"].lower() not in seen:
            seen.add(lead["email"].lower())
            unique.append(lead)
    leads = unique

    # Cap at max_leads
    return leads[:max_leads]


def _hunter_domain_search(domain, api_key, limit):
    """Search Hunter.io for emails at a domain."""
    url = "https://api.hunter.io/v2/domain-search"
    params = {
        "domain": domain,
        "api_key": api_key,
        "limit": limit,
    }
    try:
        resp = requests.get(url, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as e:
        print(f"    Hunter.io error for {domain}: {e}")
        return []

    results = []
    emails_data = data.get("data", {}).get("emails", [])
    company_name = data.get("data", {}).get("organization", domain.split(".")[0].title())

    for entry in emails_data:
        email = entry.get("value", "")
        if not email:
            continue
        first = entry.get("first_name", "")
        last = entry.get("last_name", "")
        name = f"{first} {last}".strip() if first or last else ""
        role = entry.get("position", "") or ""
        results.append({
            "name": name,
            "email": email,
            "company": company_name,
            "role": role,
        })
    return results


def _guess_domain(company_name):
    """Guess a company's domain from its name (e.g. 'Acme Corp' → 'acmecorp.com')."""
    cleaned = re.sub(r"[^a-zA-Z0-9]", "", company_name).lower()
    return f"{cleaned}.com"


def _google_find_domain(company_name, api_key, cx):
    """Use Google Custom Search to find a company's real domain."""
    query = f"{company_name} official website"
    url = "https://www.googleapis.com/customsearch/v1"
    params = {"key": api_key, "cx": cx, "q": query, "num": 1}
    try:
        resp = requests.get(url, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as e:
        print(f"    Google Search error: {e}")
        return None

    items = data.get("items", [])
    if items:
        link = items[0].get("link", "")
        match = re.search(r"https?://(?:www\.)?([^/]+)", link)
        if match:
            return match.group(1)
    return None


def _google_discover_domains(query, api_key, cx, limit):
    """Search Google CSE and extract unique domains from results."""
    url = "https://www.googleapis.com/customsearch/v1"
    params = {"key": api_key, "cx": cx, "q": query, "num": min(limit, 10)}
    try:
        resp = requests.get(url, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as e:
        print(f"    Google Search error: {e}")
        return []

    domains = []
    seen = set()
    skip_domains = {"google.com", "linkedin.com", "facebook.com", "twitter.com",
                    "youtube.com", "wikipedia.org", "crunchbase.com", "github.com"}
    for item in data.get("items", []):
        link = item.get("link", "")
        match = re.search(r"https?://(?:www\.)?([^/]+)", link)
        if match:
            domain = match.group(1).lower()
            if domain not in seen and domain not in skip_domains:
                seen.add(domain)
                domains.append(domain)
    return domains


def _google_scrape_emails(query, api_key, cx, limit):
    """Fallback: search Google and extract emails from snippets."""
    url = "https://www.googleapis.com/customsearch/v1"
    search_query = f"{query} email contact"
    params = {"key": api_key, "cx": cx, "q": search_query, "num": min(limit, 10)}
    try:
        resp = requests.get(url, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as e:
        print(f"    Google Search error: {e}")
        return []

    leads = []
    for item in data.get("items", []):
        snippet = item.get("snippet", "") + " " + item.get("title", "")
        emails = re.findall(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", snippet)
        domain = ""
        link = item.get("link", "")
        match = re.search(r"https?://(?:www\.)?([^/]+)", link)
        if match:
            domain = match.group(1)
        for email in emails:
            leads.append({
                "name": "",
                "email": email,
                "company": domain.split(".")[0].title() if domain else "",
                "role": "",
            })
    return leads


def _build_search_query(criteria):
    """Build a Google search query from criteria."""
    parts = []
    if criteria.get("industry"):
        parts.append(criteria["industry"])
    if criteria.get("company_type"):
        parts.append(criteria["company_type"])
    if criteria.get("roles"):
        parts.append(" ".join(criteria["roles"][:2]))
    if criteria.get("location"):
        parts.append(criteria["location"])
    if not parts:
        parts.append("companies")
    return " ".join(parts)


def _filter_by_roles(leads, target_roles):
    """Filter leads to those whose role matches any target role (fuzzy)."""
    filtered = []
    for lead in leads:
        role = lead.get("role", "").lower()
        if not role:
            # Keep leads with no role info — better than discarding
            filtered.append(lead)
            continue
        for target in target_roles:
            # Check if any word from the target role appears in the lead's role
            target_words = target.split()
            if any(word in role for word in target_words):
                filtered.append(lead)
                break
    return filtered
