import json
import re

from datetime import datetime, timedelta, timezone
from collections import Counter

import click
import requests
from google import genai


SKIP_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".webp", ".bmp",
    ".woff", ".woff2", ".ttf", ".eot", ".otf",
    ".lock", ".min.js", ".min.css", ".map",
    ".pyc", ".pyo", ".class", ".o", ".so", ".dll", ".exe",
    ".zip", ".tar", ".gz", ".bz2", ".7z", ".jar", ".whl",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx",
    ".mp3", ".mp4", ".wav", ".avi", ".mov",
    ".DS_Store",
}

SKIP_PATHS = {"node_modules/", "vendor/", ".git/", "__pycache__/", "dist/", "build/"}


def parse_repo_url(url):
    """Extract owner and repo from a GitHub URL."""
    match = re.match(r"https?://github\.com/([^/]+)/([^/]+?)(?:\.git)?/?$", url)
    if not match:
        raise click.BadParameter(f"Invalid GitHub repo URL: {url}")
    return match.group(1), match.group(2)


def github_get(endpoint, token=None, params=None):
    """Make an authenticated GitHub API request."""
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    resp = requests.get(f"https://api.github.com{endpoint}", headers=headers, params=params)
    resp.raise_for_status()
    return resp.json()


def fetch_file_tree(owner, repo, token):
    """Fetch the full file tree from the repo's default branch."""
    repo_info = github_get(f"/repos/{owner}/{repo}", token)
    default_branch = repo_info.get("default_branch", "main")

    tree_data = github_get(
        f"/repos/{owner}/{repo}/git/trees/{default_branch}",
        token,
        params={"recursive": "1"},
    )

    paths = []
    for item in tree_data.get("tree", []):
        if item["type"] != "blob":
            continue
        path = item["path"]
        if any(path.startswith(sp) or f"/{sp}" in path for sp in SKIP_PATHS):
            continue
        if any(path.endswith(ext) for ext in SKIP_EXTENSIONS):
            continue
        paths.append(path)

    return paths, default_branch


def identify_files_with_gemini(file_tree, problem, gemini_key):
    """Use Gemini to pick the 3-5 most relevant files for the problem."""
    client = genai.Client(api_key=gemini_key)

    tree_text = "\n".join(file_tree)
    prompt = (
        "You are a senior software engineer triaging a bug.\n\n"
        f"Problem: {problem}\n\n"
        f"Repository file tree:\n{tree_text}\n\n"
        "Return ONLY a JSON array of the 3 to 5 file paths most likely to need "
        "changes to fix this problem. No explanation, just the JSON array."
    )

    response = client.models.generate_content(
        model="gemini-2.5-flash-lite",
        contents=prompt,
    )

    text = response.text.strip()
    # Strip markdown code fences if present
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)

    files = json.loads(text)
    tree_set = set(file_tree)
    return [f for f in files if f in tree_set]


def find_top_contributors(owner, repo, files, token):
    """For each file, find the top 2 contributors in the last 90 days."""
    since = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()
    file_contributors = {}
    commit_counts = []

    for path in files:
        commits = github_get(
            f"/repos/{owner}/{repo}/commits",
            token,
            params={"path": path, "since": since, "per_page": 100},
        )
        counter = Counter()
        for c in commits:
            author = (c.get("author") or {}).get("login") or c["commit"]["author"]["name"]
            counter[author] += 1

        total = sum(counter.values())
        commit_counts.append(total)
        top = counter.most_common(2)
        file_contributors[path] = [name for name, _ in top]

    return file_contributors, commit_counts


def calculate_story_points(num_files, commit_counts):
    """Calculate story points from file count and average commit activity."""
    avg_commits = sum(commit_counts) / len(commit_counts) if commit_counts else 0
    score = num_files * avg_commits

    if score <= 5:
        return 1, score
    if score <= 10:
        return 2, score
    if score <= 20:
        return 3, score
    if score <= 40:
        return 5, score
    if score <= 70:
        return 8, score
    return 13, score


@click.command()
@click.argument("repo_url")
@click.argument("problem")
@click.option("--github-token", envvar="GITHUB_TOKEN", default=None, help="GitHub personal access token")
@click.option("--gemini-key", envvar="GEMINI_API_KEY", default=None, help="Google Gemini API key")
def main(repo_url, problem, github_token, gemini_key):
    """Analyze a GitHub repo against a problem description.

    REPO_URL: GitHub repository URL (e.g. https://github.com/owner/repo)

    PROBLEM: One-sentence description of the bug or feature
    """
    if not gemini_key:
        raise click.UsageError("Gemini API key required. Set GEMINI_API_KEY or use --gemini-key.")

    owner, repo = parse_repo_url(repo_url)
    click.echo(f"Analyzing {owner}/{repo} ...")

    # 1. Fetch file tree
    click.echo("Fetching file tree ...")
    file_tree, branch = fetch_file_tree(owner, repo, github_token)
    click.echo(f"  Found {len(file_tree)} files on '{branch}'")

    # 2. Identify relevant files via Gemini
    click.echo("Identifying relevant files with Gemini ...")
    relevant_files = identify_files_with_gemini(file_tree, problem, gemini_key)
    if not relevant_files:
        click.echo("No relevant files identified. Try rephrasing the problem.")
        raise SystemExit(1)

    # 3. Find top contributors
    click.echo("Finding top contributors ...")
    contributors, commit_counts = find_top_contributors(owner, repo, relevant_files, github_token)

    # 4. Calculate story points
    points, score = calculate_story_points(len(relevant_files), commit_counts)

    # 5. Print summary
    click.echo()
    click.echo("=" * 60)
    click.echo("SPRINT SCOPE REPORT")
    click.echo("=" * 60)
    click.echo(f"Repo:    {owner}/{repo}")
    click.echo(f"Problem: {problem}")
    click.echo()
    click.echo("FILES")
    for f in relevant_files:
        owners = contributors.get(f, [])
        owner_str = ", ".join(owners) if owners else "(no recent activity)"
        click.echo(f"  {f}")
        click.echo(f"    owners: {owner_str}")
    click.echo()
    click.echo(f"Story Points: {points}  (score: {score:.1f})")
    click.echo("=" * 60)


if __name__ == "__main__":
    main()
