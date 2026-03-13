# sprint-scope

CLI tool that analyzes a GitHub repo against a problem description to identify likely files, suggest owners, and estimate story points.

## Setup

```bash
pip install -r requirements.txt
export GEMINI_API_KEY="your-key"
export GITHUB_TOKEN="your-token"   # optional, but recommended for rate limits
```

## Usage

```bash
python sprint_scope.py <repo_url> "<problem_description>"
```

### Options

| Flag | Env Var | Description |
|------|---------|-------------|
| `--gemini-key` | `GEMINI_API_KEY` | Google Gemini API key (required) |
| `--github-token` | `GITHUB_TOKEN` | GitHub personal access token |

### Example

```bash
python sprint_scope.py https://github.com/pallets/flask \
  "Fix the session cookie not being set on redirect responses"
```
