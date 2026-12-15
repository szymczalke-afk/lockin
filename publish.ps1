# Publishes Lockin on GitHub: the code, the website (GitHub Pages) and LockinSetup.exe (a Release).
# First time: install GitHub CLI (winget install GitHub.cli), then run `gh auth login` once.
# Every update: raise VERSION in app\version.py, then run this script again (it builds LockinSetup.exe itself).
# Installed copies see the new Release and offer the update in the app.
param([string]$Repo = "lockin")
# native tools (git, gh) write progress to stderr; failures are caught by $LASTEXITCODE checks below
$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot

if (-not (Get-Command gh -ErrorAction SilentlyContinue)) { throw "GitHub CLI missing. Run: winget install GitHub.cli   then: gh auth login" }
gh auth status *> $null
if ($LASTEXITCODE -ne 0) { throw "Not logged in to GitHub. Run: gh auth login" }

$setup = "dist\LockinSetup.exe"
$version = ([regex]'VERSION = "(\d+\.\d+\.\d+)"').Match((Get-Content app\version.py -Raw)).Groups[1].Value
$tag = "v$version"

# Never publish private files: .env and data\ (accounts, sessions, settings) are in .gitignore.
foreach ($must in ".env", "data/", ".venv/") {
  if (-not (Select-String -Path .gitignore -SimpleMatch -Pattern $must -Quiet)) { throw ".gitignore must contain $must" }
}

if (-not (Test-Path .git)) { git init -b main | Out-Null }
git config core.autocrlf false
if (-not (git config user.name)) {  # commit as your GitHub account, with its private noreply address
  $login = gh api user -q .login; $id = gh api user -q .id
  git config user.name $login; git config user.email "$id+$login@users.noreply.github.com"
}
git add -A
git diff --cached --quiet
if ($LASTEXITCODE -ne 0) { git commit -m "Lockin $tag" | Out-Null }

git remote get-url origin *> $null
if ($LASTEXITCODE -ne 0) {
  gh repo create $Repo --public --source . --remote origin --description "Lockin - League of Legends companion for Windows"
  if ($LASTEXITCODE -ne 0) { throw "Could not create the GitHub repository" }
}
git push -u origin main
if ($LASTEXITCODE -ne 0) { throw "git push failed" }

$full = gh repo view --json nameWithOwner -q .nameWithOwner
# installed copies look for updates in this repository's Releases
$vf = Get-Content app\version.py -Raw
$vf2 = $vf -replace 'REPO = ".*"', "REPO = `"$full`""
if ($vf2 -ne $vf) { Set-Content app\version.py $vf2 -NoNewline -Encoding utf8 }
& .venv\Scripts\python.exe build_exe.py
if ($LASTEXITCODE -ne 0) { throw "Build failed" }
git add -A
git diff --cached --quiet
if ($LASTEXITCODE -ne 0) { git commit -m "Lockin $tag build" | Out-Null; git push origin main }
# Website: Pages built by .github/workflows/pages.yml (ignore "already enabled")
gh api -X POST "repos/$full/pages" -f build_type=workflow *> $null
gh workflow run pages.yml *> $null

# Installer: one Release per version; re-running uploads the new build over the old file
gh release view $tag *> $null
if ($LASTEXITCODE -eq 0) { gh release upload $tag $setup --clobber }
else { gh release create $tag $setup --title "Lockin $version" --notes "Download LockinSetup.exe, open it and click Install." }
if ($LASTEXITCODE -ne 0) { throw "Release upload failed" }

$owner, $name = $full -split "/"
Write-Host ""
Write-Host "Done. Website (ready in 1-2 minutes): https://$($owner.ToLower()).github.io/$name/"
Write-Host "Direct download: https://github.com/$full/releases/latest/download/LockinSetup.exe"
