# Upload to GitHub

## Option A - one command helper

```bash
bash scripts/init_git_and_push.sh <github_repo_url>
```

Example:

```bash
bash scripts/init_git_and_push.sh git@github.com:<user>/<repo>.git
```

## Option B - manual

```bash
git init
git add .
git commit -m "refactor: split scraper/transform/export pipeline"
git branch -M main
git remote add origin <github_repo_url>
git push -u origin main
```

## Notes

- Ensure your local git credentials are configured.
- If remote already has history, pull/rebase first.
