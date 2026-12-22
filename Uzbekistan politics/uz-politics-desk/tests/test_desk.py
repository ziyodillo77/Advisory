"""Offline tests: synthetic feeds only, no network."""
import datetime as dt
import html
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import desk  # noqa: E402

NOW = dt.datetime(2026, 12, 4, 12, tzinfo=dt.timezone.utc)


def rss(items):
    body = "".join(
        f"<item><title>{html.escape(t)}</title><link>{l}</link><description>{html.escape(s)}</description><pubDate>{d}</pubDate>{f'<source url=\"x\">{o}</source>' if o else ''}</item>"
        for t, l, s, d, o in items)
    return f'<?xml version="1.0"?><rss version="2.0"><channel>{body}</channel></rss>'.encode()


CFG = {
    "tiers": {},
    "sources": [
        {"id": "off", "name": "Official", "outlet": "UzA", "tier": "A", "kind": "rss", "url": "x"},
        {"id": "dom", "name": "Domestic", "outlet": "Kun.uz", "tier": "B", "kind": "rss", "url": "x"},
        {"id": "dom_ru", "name": "Domestic RU", "outlet": "Kun.uz", "tier": "B", "kind": "rss", "url": "x"},
        {"id": "for", "name": "Foreign", "outlet": "RFE/RL", "tier": "D", "kind": "rss", "url": "x"},
        {"id": "agg", "name": "Aggregator", "tier": "E", "kind": "gnews", "query": "q"},
        {"id": "gov", "name": "Foreign MFA", "outlet": "MFA of Russia", "tier": "F", "kind": "gnews", "query": "q"},
    ],
    "outlet_tiers": {"Eurasianet": "D", "Gazeta.uz": "B"},
    "aliases": {"Газета.uz": "Gazeta.uz"},
}
FC = {
    "topics": {
        "security": {"label": "Security", "kw": ["security service", "задержан", "detained"]},
        "succession": {"label": "Succession", "kw": ["mirziyoyeva", "мирзиёева"]},
        "foreign": {"label": "Foreign", "kw": ["russia"], "needs_uz": True},
        "health": {"label": "Health", "kw": ["hospitalized", "visit postponed"], "require": ["mirziyoyev", "president"]},
    },
    "forecasts": [
        {"id": "f3", "up": ["detained", "задержан"], "down": [], "require": ["chief", "глава"]},
        {"id": "f1", "up": [], "down": ["hospital"]},
    ],
}
D1 = "Thu, 03 Dec 2026 10:00:00 GMT"
OLD = "Mon, 02 Nov 2026 10:00:00 GMT"


class ParseTests(unittest.TestCase):
    def test_rss_and_gnews_suffix(self):
        items = desk.parse_feed(rss([("Story title - Eurasianet", "http://a", "<b>x</b>", D1, "Eurasianet")]))
        self.assertEqual(items[0]["title"], "Story title")
        self.assertEqual(items[0]["outlet"], "Eurasianet")
        self.assertEqual(items[0]["summary"], "x")
        self.assertEqual(items[0]["published"].day, 3)

    def test_atom(self):
        data = b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>T</title><link href="http://b"/><updated>2026-12-03T10:00:00Z</updated></entry></feed>'
        self.assertEqual(desk.parse_feed(data)[0]["link"], "http://b")

    def test_uzbek_apostrophes_normalised(self):
        self.assertEqual(desk.norm("O‘zbekiston"), "O'zbekiston")


class AnalyseTests(unittest.TestCase):
    def run_feeds(self, feeds):
        with tempfile.TemporaryDirectory() as tmp:
            for sid, data in feeds.items():
                Path(tmp, f"{sid}.xml").write_bytes(data)
            items, status = desk.collect(CFG, 7, Path(tmp))
        return items, status, desk.analyse(items, CFG, FC, 7, NOW)

    def test_missing_source_reported_not_fatal(self):
        _, status, _ = self.run_feeds({"dom": rss([])})
        failed = {s["id"] for s in status if not s["ok"]}
        self.assertEqual(failed, {"off", "dom_ru", "for", "agg", "gov"})

    def test_filters_old_unrelated_and_foreign_without_uz(self):
        _, _, (kept, *_ ) = self.run_feeds({
            "dom": rss([("Former security service chief detained", "http://1", "", D1, None),
                        ("Football results", "http://2", "", D1, None),
                        ("Old: security service chief detained", "http://3", "", OLD, None),
                        ("Russia and the UN", "http://4", "", D1, None)]),
            "for": rss([("Security service chief detained in Kyrgyzstan", "http://5", "", D1, None)]),
        })
        self.assertEqual([k["link"] for k in kept], ["http://1"])

    def test_cross_language_cluster_and_one_outlet_counts_once(self):
        _, _, (kept, clusters, *_ ) = self.run_feeds({
            "dom": rss([("Saida Mirziyoyeva meets Putin in the Kremlin, security talks", "http://1", "", D1, None)]),
            "dom_ru": rss([("Саида Мирзиёева встретилась с Путиным в Кремле: безопасность и СГБ", "http://2", "", D1, None)]),
        })
        self.assertEqual(len(clusters), 1)
        self.assertEqual(clusters[0]["outlets"], ["Kun.uz"])
        self.assertEqual(clusters[0]["status"], "single-source")

    def test_corroboration_levels(self):
        _, _, (kept, clusters, *_ ) = self.run_feeds({
            "off": rss([("Uzbekistan state security service officer detained in fraud case", "http://1", "", D1, None)]),
            "for": rss([("Uzbekistan state security service officer detained in fraud case, sources say", "http://2", "", D1, None)]),
            "agg": rss([("Uzbek blogger detained over posts - Random Blog", "http://3", "", D1, "Random Blog"),
                        ("Uzbekistan Russia talks - Газета.uz", "http://4", "", D1, "Газета.uz")]),
        })
        by_link = {c["items"][0]["link"]: c for c in clusters}
        statuses = {c["status"] for c in clusters}
        self.assertIn("official", statuses)
        self.assertIn("unknown-outlet", statuses)
        gz = [i for i in kept if i["link"] == "http://4"][0]
        self.assertEqual((gz["outlet"], gz["tier"]), ("Gazeta.uz", "B"))

    def test_signpost_require(self):
        _, _, (_, _, signposts, _) = self.run_feeds({
            "dom": rss([("Uzbekistan: bank chief detained", "http://1", "", D1, None),
                        ("Uzbekistan: 47 fraudsters detained", "http://2", "", D1, None)]),
        })
        self.assertEqual([r["item"]["link"] for r in signposts["f3"]], ["http://1"])
        self.assertEqual(signposts["f1"], [])

    def test_render_smoke(self):
        items, status, (kept, clusters, signposts, trend) = self.run_feeds({
            "dom": rss([("Uzbekistan security chief <script> detained", "http://1", "", D1, None)])})
        fc = dict(FC, as_of="2026-12-04", method="m", briefing=[{"title": "b", "text": "t", "sources": ["https://kun.uz/x"]}])
        fc["forecasts"] = [dict(f, question="Q?", horizon="2027", p=0.5, why="w") for f in FC["forecasts"]]
        cfg = dict(CFG, tiers={"A": {"label": "Official", "use": "u"}})
        page = desk.render(fc, cfg, status, kept, clusters, signposts, trend, 7, NOW, desk.presence(items, 7, NOW))
        self.assertNotIn("<script> detained", page)   # markup in feed text never reaches the page
        self.assertIn("Uzbekistan security chief", page)
        self.assertIn("sources failed this run", page)
        self.assertIn("President in official coverage", page)

    def test_resolved_forecast_shows_outcome_and_original_p(self):
        items, status, (kept, clusters, signposts, trend) = self.run_feeds({"dom": rss([])})
        fc = dict(FC, as_of="2026-12-04", method="m", briefing=[])
        fc["forecasts"] = [dict(FC["forecasts"][0], question="Q?", horizon="2026-12-31", p=0.25, why="w",
                                resolved={"outcome": True, "date": "2026-12-04", "note": "elected", "sources": ["https://kun.uz/x"]})]
        page = desk.render(fc, dict(CFG, tiers={}), status, kept, clusters, signposts, trend, 7, NOW)
        self.assertIn(">YES<", page)
        self.assertIn("forecast was 25%", page)


class HealthAndDiplomacyTests(AnalyseTests):
    def test_health_topic_needs_the_president(self):
        _, _, (kept, *_ ) = self.run_feeds({
            "dom": rss([("Mirziyoyev hospitalized, sources claim", "http://1", "", D1, None),
                        ("Tashkent: 12 workers hospitalized after gas leak", "http://2", "", D1, None)])})
        self.assertEqual([(k["link"], k["topics"]) for k in kept], [("http://1", ["health"])])

    def test_foreign_government_item_must_name_uzbekistan(self):
        _, _, (kept, *_ ) = self.run_feeds({
            "gov": rss([("Lavrov meets Uzbek foreign minister; Russia and Uzbekistan sign plan", "http://1", "", D1, None),
                        ("Russia and the UN Security Council", "http://2", "", D1, None)])})
        self.assertEqual([(k["link"], k["outlet"], k["tier"]) for k in kept], [("http://1", "MFA of Russia", "F")])


class PresenceTests(unittest.TestCase):
    def item(self, title, day, tier="A"):
        return {"title": title, "summary": "", "source_tier": tier, "source_name": "UzA", "source_outlet": "UzA",
                "link": f"http://{day}", "published": dt.datetime(2026, 12, day, 9, tzinfo=dt.timezone.utc)}

    def test_gap_and_latest(self):
        items = [self.item("President Mirziyoyev receives minister", 1),
                 self.item("Weather in Tashkent", 2),
                 self.item("President Mirziyoyev sends greetings", 3, tier="B"),   # not official: ignored
                 self.item("Prezident Shavkat Mirziyoyev qurultoyga murojaat", 4)]
        p = desk.presence(items, 7, NOW)
        self.assertEqual(p["n"], 2)
        self.assertEqual(p["last"]["link"], "http://4")
        self.assertEqual(p["max_gap_days"], 3.0)          # 1 Dec 09:00 -> 4 Dec 09:00; before the first item is feed depth
        self.assertEqual(p["since_last_days"], 0.1)

    def test_no_official_items(self):
        p = desk.presence([self.item("Weather", 3)], 7, NOW)
        self.assertEqual((p["n"], p["last"]), (0, None))
        self.assertEqual(p["max_gap_days"], 7.0)


class ConfigTests(unittest.TestCase):
    def test_real_config_is_consistent(self):
        sources, fc = desk.load_config()
        ids = [s["id"] for s in sources["sources"]]
        self.assertEqual(len(ids), len(set(ids)))
        for s in sources["sources"]:
            self.assertIn(s["tier"], sources["tiers"])
            self.assertTrue(s.get("url") or s.get("query"))
        for f in fc["forecasts"]:
            self.assertTrue(0 < f["p"] < 1, f["id"])
            dt.date.fromisoformat(f["horizon"])
        for alias, canon in sources["aliases"].items():
            if not alias.startswith("_"):
                self.assertIn(canon, sources["outlet_tiers"], alias)


if __name__ == "__main__":
    unittest.main()
