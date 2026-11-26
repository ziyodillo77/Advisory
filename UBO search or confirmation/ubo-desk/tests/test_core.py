"""Offline tests: matching, UBO maths, risk rules, audit chain, local index.

All entities below are synthetic. Run: python3 -m unittest discover -s tests -v
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ubo import index, risk, store, ubo_calc  # noqa: E402
from ubo.match import compare, jaro_winkler, name_score, normalize, phonetic  # noqa: E402


class Matching(unittest.TestCase):
    def test_jaro_winkler_reference_values(self):
        self.assertAlmostEqual(jaro_winkler("martha", "marhta"), 0.961, places=3)
        self.assertAlmostEqual(jaro_winkler("dixon", "dicksonx"), 0.813, places=3)
        self.assertEqual(jaro_winkler("abc", "abc"), 1.0)
        self.assertEqual(jaro_winkler("", "abc"), 0.0)

    def test_cyrillic_and_uzbek_transliteration(self):
        self.assertEqual(normalize("Каримова Гульнара", "person"), "karimova gulnara")
        self.assertEqual(normalize("Ўзбекнефтгаз АЖ"), "ozbekneftgaz")
        self.assertEqual(normalize("O‘zbekneftgaz AJ"), "ozbekneftgaz")

    def test_legal_forms_ignored_for_companies(self):
        s, _ = name_score("Romashka LLC", "ООО Ромашка", "org")
        self.assertEqual(s, 100.0)

    def test_word_order_and_spelling_variants(self):
        self.assertEqual(name_score("Ivan Petrov", "PETROV, Ivan", "person")[0], 100.0)
        self.assertGreaterEqual(name_score("Mirziyoev Shavkat", "Shavkat Mirziyoyev", "person")[0], 90)
        self.assertEqual(phonetic("karimova"), phonetic("karimowa"))
        self.assertEqual(phonetic("muhammad"), phonetic("mohammed"))

    def test_different_people_score_low(self):
        self.assertLess(name_score("Ivan Petrov", "Olga Sidorova", "person")[0], 70)
        # shared first name, different surname: must not reach review level (regression)
        self.assertLess(name_score("Aziza Karimbekova", "Aziza Orzhanbekova", "person")[0], 75)
        self.assertLess(name_score("Zarina Usmonova Trading", "Vigorous Trading Limited", "org")[0], 60)
        self.assertEqual(name_score("Uzbekneftegaz", "Uzbek Neftegaz", "org")[0], 98.0)

    def test_birth_year_conflict_lowers_score(self):
        cand = {"names": ["Ivan Petrov"], "kind": "person", "dob": "1960-01-01"}
        same = compare({"name": "Ivan Petrov", "kind": "person", "dob": "1960"}, cand)[0]
        other = compare({"name": "Ivan Petrov", "kind": "person", "dob": "1985"}, cand)[0]
        self.assertGreater(same, 99)
        self.assertLess(other, 80)

    def test_type_mismatch_penalised(self):
        cand = {"names": ["Atlas Trading"], "kind": "org"}
        self.assertLess(compare({"name": "Atlas Trading", "kind": "person"}, cand)[0], 75)


class UBOMaths(unittest.TestCase):
    def test_indirect_multiplication(self):
        r = ubo_calc.compute([
            {"owner": "HoldCo Ltd", "owned": "Target", "pct": 60, "kind": "org"},
            {"owner": "Alice", "owned": "HoldCo Ltd", "pct": 50, "kind": "person"},
            {"owner": "Bob", "owned": "HoldCo Ltd", "pct": 50, "kind": "person"},
            {"owner": "Carol", "owned": "Target", "pct": 40, "kind": "person"},
        ], "Target")
        pct = {o["name"]: o["effective_pct"] for o in r["owners"]}
        self.assertEqual(pct, {"Alice": 30.0, "Bob": 30.0, "Carol": 40.0})
        self.assertEqual({u["name"] for u in r["ubos"]}, {"Alice", "Bob", "Carol"})

    def test_multi_path_ownership_is_summed(self):
        r = ubo_calc.compute([
            {"owner": "A Co", "owned": "Target", "pct": 50, "kind": "org"},
            {"owner": "B Co", "owned": "Target", "pct": 50, "kind": "org"},
            {"owner": "Dan", "owned": "A Co", "pct": 20, "kind": "person"},
            {"owner": "Dan", "owned": "B Co", "pct": 20, "kind": "person"},
            {"owner": "Eve", "owned": "A Co", "pct": 80, "kind": "person"},
            {"owner": "Fay", "owned": "B Co", "pct": 80, "kind": "person"},
        ], "Target")
        dan = next(o for o in r["owners"] if o["name"] == "Dan")
        self.assertAlmostEqual(dan["effective_pct"], 20.0)
        self.assertEqual(len(dan["paths"]), 2)
        self.assertFalse(dan["ubo"])  # 20% < 25%, no control chain
        eve = next(o for o in r["owners"] if o["name"] == "Eve")
        self.assertAlmostEqual(eve["effective_pct"], 40.0)

    def test_majority_control_chain(self):
        r = ubo_calc.compute([
            {"owner": "Mid Co", "owned": "Target", "pct": 51, "kind": "org"},
            {"owner": "Gus", "owned": "Mid Co", "pct": 45, "kind": "person"},
            {"owner": "Top Co", "owned": "Mid Co", "pct": 55, "kind": "org"},
            {"owner": "Hal", "owned": "Top Co", "pct": 40, "kind": "person"},
            {"owner": "Ian", "owned": "Top Co", "pct": 60, "kind": "person"},
        ], "Target")
        ian = next(o for o in r["owners"] if o["name"] == "Ian")
        self.assertTrue(ian["control"])
        self.assertTrue(ian["ubo"])  # 16.83% but controls every level
        self.assertLess(ian["effective_pct"], 25)

    def test_circular_ownership_flagged_and_terminates(self):
        r = ubo_calc.compute([
            {"owner": "X Co", "owned": "Target", "pct": 100, "kind": "org"},
            {"owner": "Y Co", "owned": "X Co", "pct": 100, "kind": "org"},
            {"owner": "X Co", "owned": "Y Co", "pct": 100, "kind": "org"},
        ], "Target")
        self.assertTrue(any("Circular" in f for f in r["flags"]))
        self.assertFalse(r["ubos"])

    def test_chain_ending_at_company_and_nominee(self):
        r = ubo_calc.compute([
            {"owner": "Seaside Nominees Ltd", "owned": "Target", "pct": 100, "kind": "org"},  # plural form (regression)
        ], "Target")
        text = " ".join(r["flags"])
        self.assertIn("ends at a company", text)
        self.assertIn("Possible nominee/trust/bearer layer", text)
        self.assertIn("No natural person", text)

    def test_unknown_percentage_and_bad_input(self):
        r = ubo_calc.compute([{"owner": "Jo", "owned": "Target", "pct": None, "kind": "person"}], "Target")
        self.assertIn("unknown %", r["owners"][0]["notes"][0])
        with self.assertRaises(ValueError):
            ubo_calc.compute([{"owner": "Jo", "owned": "Target", "pct": 140}], "Target")
        over = ubo_calc.compute([{"owner": "A", "owned": "T", "pct": 70}, {"owner": "B", "owned": "T", "pct": 70}], "T")
        self.assertTrue(any("over 100%" in f for f in over["flags"]))


def src(name, hits, status="ok"):
    return {"source": name, "status": status, "retrieved_at": "2026-11-26T00:00:00+00:00", "hits": hits, "note": ""}


class Risk(unittest.TestCase):
    J = {"as_of": "test", "fatf_call_for_action": {"IR": "Iran"}, "fatf_increased_monitoring": {}, "offshore_layering": {"VG": "BVI"}}

    def test_strong_sanctions_hit_is_critical_until_reviewed(self):
        h = {"id": "list:ofac:1", "title": "X", "score": 97, "why": [], "pillar": "sanctions"}
        r = risk.rate([src("Local lists", [h]), src("ICIJ Offshore Leaks", [])], {}, self.J)
        self.assertEqual(r["overall"], "critical")
        self.assertIn("provisional", r["verdict"])

    def test_false_positive_removes_hit(self):
        h = {"id": "list:ofac:1", "title": "X", "score": 97, "why": [], "pillar": "sanctions"}
        r = risk.rate([src("Local lists", [h]), src("ICIJ Offshore Leaks", [])],
                      {"list:ofac:1": {"decision": "false_positive"}}, self.J)
        self.assertEqual(r["overall"], "low")
        self.assertEqual(r["verdict"], "LOW")

    def test_weak_hit_below_pillar_threshold_ignored(self):
        h = {"id": "list:ofac:2", "title": "X", "score": 78, "why": [], "pillar": "sanctions"}
        r = risk.rate([src("Local lists", [h]), src("ICIJ Offshore Leaks", [])], {}, self.J)
        self.assertEqual(r["overall"], "low")

    def test_failed_core_source_is_incomplete_not_clear(self):
        r = risk.rate([src("Local lists", [], "failed"), src("ICIJ Offshore Leaks", [])], {}, self.J)
        self.assertTrue(r["verdict"].startswith("INCOMPLETE"))

    def test_jurisdiction(self):
        r = risk.rate([src("Local lists", []), src("ICIJ Offshore Leaks", [])], {}, self.J, "ir")
        self.assertEqual(r["overall"], "high")
        r = risk.rate([src("Local lists", []), src("ICIJ Offshore Leaks", [])], {}, self.J, "VG")
        self.assertEqual(r["overall"], "medium")


class AuditAndIndex(unittest.TestCase):
    def test_audit_chain_detects_tampering(self):
        with tempfile.TemporaryDirectory() as d:
            s = store.Store(Path(d) / "c.sqlite", "tester")
            cid = s.save_case({"name": "Test Subject"}, {"sources": [], "risk": {"verdict": "LOW"}})
            s.dispose(cid, "list:x:1", "false_positive", "DOB differs by 20 years")
            with self.assertRaises(ValueError):
                s.dispose(cid, "list:x:1", "confirmed", "short")
            self.assertTrue(s.verify()["ok"])
            s.con.execute("UPDATE audit SET detail='{}' WHERE seq=1")
            s.con.commit()
            self.assertEqual(s.verify(), {"ok": False, "broken_at": 1, "checked": 0})

    def test_index_round_trip_with_synthetic_list(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            csv_path = d / "os.csv"
            csv_path.write_text(
                '"id","schema","name","aliases","birth_date","countries","addresses","identifiers","sanctions","phones","emails","program_ids","dataset","first_seen","last_seen","last_change"\n'
                '"t1","Person","Ivan Petrovich SIDORENKO","Иван Сидоренко;Ivan Sidorenko","1971-03-02","ru","","","","","","SYN","Synthetic list","","",""\n'
                '"t2","Company","Bluewater Shipping LLC","","","pa","","","","","","SYN","Synthetic list","","",""\n',
                encoding="utf-8")
            con = index.connect(d / "i.sqlite")
            self.assertEqual(index.load_opensanctions(con, csv_path, "sanctions"), 2)
            r = index.search(con, {"name": "Сидоренко Иван", "kind": "person"})
            self.assertEqual(r[0]["ext_id"], "t1")
            self.assertGreaterEqual(r[0]["score"], 95)
            r = index.search(con, {"name": "Bluewater Shipping Ltd", "kind": "org"})
            self.assertEqual(r[0]["ext_id"], "t2")
            self.assertEqual(index.search(con, {"name": "Totally Unrelated Name"}), [])
            # reloading replaces, never duplicates
            index.load_opensanctions(con, csv_path, "sanctions")
            self.assertEqual(con.execute("SELECT COUNT(*) FROM entities").fetchone()[0], 2)


if __name__ == "__main__":
    unittest.main()
