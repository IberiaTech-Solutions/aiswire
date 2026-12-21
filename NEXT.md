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
- **Search Console:** aiswire.com added and verified Dec 21, 2026; the sitemap is submitted in the Dec 23 runbook's step 5. Later: watch Indexing → Pages for the six URLs.
- **Done Dec 21, 2026: main is protected on GitHub.** Force pushes and deletion are blocked; nothing else is on (see
  the Dec 23 runbook in BUILD.md for why). Still open: make CI's checks ("tests" and "gitleaks", workflow "CI",
  .github/workflows/ci.yml) required before a change lands on main. That needs a way to land the change that a
  required check doesn't block, so it waits until after the launch push.
- **Vercel's GitHub permission request** (Actions read, Workflows read and write) was left unaccepted on Dec 21, 2026
  (Luis: "Leave as is"). Vercel keeps its current permissions and still deploys. Accept only if a Vercel feature
  needs it.
