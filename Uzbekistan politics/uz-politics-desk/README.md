# Uzbekistan Politics Desk

A local tool that reads 32 rated sources on Uzbek politics (news, official, diplomatic, security-service and think-tank), groups the same story across outlets and languages (EN / RU / UZ), and labels how well each story is confirmed. It also tracks the warning signs ("signposts") for a dated set of forecasts. Python 3.9+ standard library only, so there is nothing to install.

## Run

```bash
cd "Uzbekistan politics/uz-politics-desk"
python3 desk.py                 # last 7 days, writes report.html and opens it
python3 desk.py --days 14       # longer window
```

Or double-click `Start Politics Desk.command`. Each run also saves a JSON snapshot in `data/` so you can compare runs.

`python3 -m unittest discover -s tests` runs the offline tests (synthetic feeds, no network).

## What the report shows

1. **What is going on**: a dated briefing with links (`config/forecasts.json` → `briefing`).
2. **Forecasts**: 14 questions, each with a probability, a horizon, the reasoning, and the signposts that matched this run. A flag such as "3 signpost hits: re-score" means new evidence touched the question. Read it, then change `p` and `as_of` by hand.
3. **President in official coverage**: official items (UzA, president.uz, MFA) that show the president at work, by day, with the longest gap. This is the health signal that does not depend on rumours. A gap is a reason to look (travel? holiday?), not a finding.
4. **Topic heat**: political items in the first and second half of the window, by topic (succession, the president's health and public presence, security services, anti-corruption, personnel, parliament and elections, rights, foreign policy, economy with political risk, cyber and leaks).
5. **Stories**: each story with its outlets and a label:
   - **Official**: a state source carries it. That tells you what the state says, not what it leaves out.
   - **Corroborated**: two or more different outlets. The same outlet in two languages counts once.
   - **Single source**: a lead, not a fact.
   - **Unknown outlet**: it came through Google News from an outlet not rated in `config/sources.json`. Check who runs it first.
6. **Sources**: which feeds worked this run. When a source fails, a missing story means nothing.

## Sources and tiers

| Tier | Who | Use |
|---|---|---|
| A Official | UzA, president.uz | What the state says. Silent on elite arrests until a decision is final |
| B Domestic private | Kun.uz (EN, UZ), Gazeta.uz (EN, RU), Spot.uz, Yep.uz | Fast on decrees and appointments; self-censors on the ruling family and security services |
| C State-aligned | Daryo.uz, UzDaily (and Russian or Azerbaijani state media seen via aggregators) | Close to the official line; skips embarrassing news |
| D Foreign / exile independent | Ozodlik (RFE/RL), RFE/RL, Eurasianet, Fergana, Times of Central Asia, The Diplomat, Asia-Plus | Often first on detentions and purges, often from anonymous sources |
| T Analysis / think tank | Carnegie, Crisis Group, Jamestown, CABAR, CACI Analyst | Context, and what governments brief privately; slow |
| F Foreign government | US State Department, Russian MFA, EEAS, Kremlin | The public side of the diplomatic channel: that state's position only |
| E Aggregator | Google News queries: politics, the ruling party, diplomacy (ambassadors, foreign minister), the State Security Service (SGB), security and intelligence, the president's health | Discovery; every hit is re-labelled with its real outlet |

Ozodlik, RFE/RL, Eurasianet, Fergana and president.uz have no usable public RSS feed, so the tool reaches them through Google News `site:` queries.

**Diplomatic channels and intelligence: what this can and cannot see.** It reads the *public* side only: the Uzbek MFA and embassies, foreign ministries' statements, ambassador appointments and meetings, and press coverage of the SGB. Diplomatic cables and intelligence reporting are not public; the nearest open substitutes are think-tank analysis (tier T) and published assessments such as the US ODNI Annual Threat Assessment (once a year; read it by hand). Google News does not index kremlin.ru or the Chinese MFA, so those are reached only through outlets that quote them.

**Not covered automatically:** Telegram channels (where much Uzbek political news breaks first), lex.uz (laws and decrees), court records, anything classified. Check these by hand for anything that matters.

## Keeping it honest

- The forecasts are **analyst judgement**, dated `as_of`. They are not computed from the feed. The tool shows when the evidence moves; a person re-scores.
- Re-score after each signpost flag, and in any case monthly. When a question resolves, write down the outcome next to the probability so calibration can be checked later.
- Anonymous "audio leak" or "hacked data" stories on unknown sites are information operations until a known outlet confirms them.
- Edit `config/sources.json` to add an outlet or re-rate one, and `config/forecasts.json` to add questions, keywords or signposts. Keywords are lower-case substrings; `require` makes a signpost fire only when another word is also present.
