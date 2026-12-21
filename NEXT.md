# After the launch

Recorded Dec 21, 2026, from Luis's second review pass. Not built before Dec 23; each waits for its own go.

- **The alternatives comparison** from the README onto the home page.
- **A recommended marker on Port** in the Plans section.
- **Copy for when Charleston 1 goes down:** what a subscriber sees, and what we do.
- **The station JSON's `days[].messages`:** 118,451 for Dec 21, against about 22,000 from the same station's hourly
  bars. Define it where it appears, or drop it.
- **The station chart's empty hours on the afternoon of Dec 20:** the station started that evening; say so on the
  chart instead of showing zeros.
- **Spacing below the sample message box and below the closing button.**
- **Coverage table headers** wrapping to two lines.
- **www.aiswire.com and aiswire.com both serve every page.** The pages now name aiswire.com as their canonical
  address. Redirecting www to aiswire.com is a domain setting in Vercel (Luis's dashboard).
- **Search Console:** add aiswire.com and submit https://aiswire.com/sitemap.xml (Luis's Google account).
- **Protect main on GitHub** (checked Dec 21, 2026: no rulesets or branch rules): block force-pushes and deletion of
  main, and require CI's tests and gitleaks to pass before a merge.
- **Vercel's GitHub permission request** (Actions read, Workflows read and write) was left unaccepted on Dec 21, 2026
  (Luis: "Leave as is"). Vercel keeps its current permissions and still deploys. Accept only if a Vercel feature
  needs it.
