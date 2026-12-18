# AIFS Snowfall Forecast Map (GitHub Pages)

Automated Python pipeline using GitHub Actions to pull **ECMWF AIFS Open Data**, diagnose precipitation type (snow vs. rain/mix), apply a variable Snow-to-Liquid Ratio (SLR), and render a cartographically styled snowfall map deployed to GitHub Pages.

## Setup

1. Create a new GitHub repository and push these files.
2. Go to **Settings -> Pages** and set the source to **Deploy from a branch** -> `main` -> `/docs`.
3. Trigger the workflow manually from the **Actions** tab (**Update AIFS Snowfall Map** -> **Run workflow**) to generate the first `docs/latest_snowfall.png`.
