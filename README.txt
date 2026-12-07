ManagerLab Cloud – GitHub Pages
1. Alle Projektdateien inklusive .github/workflows/pages.yml hochladen.
2. Settings > Pages > Source: GitHub Actions. Actions > ManagerLab hourly > Run workflow.
3. Adresse: https://tobiditt.github.io/ManagerLab/
4. Erst nach Prüfung der öffentlichen Weiterveröffentlichungsrechte aller aktivierten Quellen: Settings > Secrets and variables > Actions > Variables: ALLOW_PUBLIC_DATA = yes. Token ausschließlich als Secret KICKBASE_TOKEN hinterlegen. sources.json enthält nur öffentliche autorisierte Feed-URLs, niemals Zugangsdaten. Keine privaten Ligadaten veröffentlichen.
5. Stündlicher Lauf Minute 17, mögliche Verzögerungen. API und Feeds nicht live getestet. Instagram und Transfermarkt benötigen autorisierte Feeds.
