# GitHub-CLI im Browser anmelden, ohne dass im Terminal Enter nötig ist:
# gh zeigt einen Code an und wartet, bis er auf github.com/login/device bestätigt wurde.
'' | gh auth login --hostname github.com --git-protocol https --web
gh auth setup-git
gh auth status
