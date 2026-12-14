import pathlib, re, unittest
ROOT = pathlib.Path(__file__).parent
DOCS = ["README.md","CLAIMS.md","docs/CASE_STUDY.md","docs/DEMO_SCRIPT.md","docs/CV_BULLETS.md","CHANGELOG.md"]
BANNED = [r"AI-powered", r"automated pricing", r"auto-pric", r"market size of", r"TAM of", r"\d[\d,]*\+? lines of code", r"line-count", r"reduces BA effort", r"industry-standard estimate"]
class TestPhase5(unittest.TestCase):
    def texts(self):
        return {d:(ROOT/d).read_text(encoding="utf-8") for d in DOCS}
    def test_docs_exist(self):
        for d in DOCS: self.assertTrue((ROOT/d).exists(), d)
    def test_no_banned_claims(self):
        for d,t in self.texts().items():
            for pat in BANNED:
                # NOT-list mentions are negations; flag only affirmative use outside NOT/limitations context lines
                for line in t.splitlines():
                    if re.search(pat, line, re.I) and not re.search(r"\b(no|not|never|do not|without)\b", line, re.I):
                        self.fail(f"{pat} in {d}: {line}")
    def test_verified_numbers_present(self):
        readme=(ROOT/"README.md").read_text(encoding="utf-8")
        for s in ["113.92","121.19","0.989","0.729","8502","Estimable with wide range"]:
            self.assertIn(s, readme)
    def test_no_invented_repo_url(self):
        for d,t in self.texts().items():
            self.assertNotRegex(t, r"github\.com/\S+", d)
    def test_version_and_ci(self):
        self.assertEqual((ROOT/"VERSION").read_text().strip(), "3.0.0")
        ci=(ROOT/".github/workflows/tests.yml").read_text()
        self.assertIn("unittest discover", ci)
if __name__=="__main__": unittest.main()
