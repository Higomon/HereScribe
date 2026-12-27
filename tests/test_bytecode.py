"""部品を読み込みの速い形にする。"""

from pathlib import Path
import tempfile
import unittest

from . import support
import bytecode


class Make(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.venv = Path(temp.name)
        self.lib = self.venv / "lib"
        self.lib.mkdir()
        (self.lib / "good.py").write_text("x = 1\n")
        (self.lib / "bad.py").write_text("print 1\n")
        support.start(self, bytecode, process=None, closed=False)

    def made(self):
        return sorted(p.name.split(".")[0] for p in self.lib.rglob("*.pyc"))

    def test_made_once_even_with_a_broken_sample(self):
        bytecode.make(self.venv, self.lib)
        self.assertEqual(self.made(), ["good"])
        self.assertTrue((self.venv / "compiled").exists())
        (self.lib / "later.py").write_text("y = 1\n")
        bytecode.make(self.venv, self.lib)
        self.assertEqual(self.made(), ["good"])

    def test_not_started_while_closing(self):
        bytecode.close()
        bytecode.make(self.venv, self.lib)
        self.assertEqual(self.made(), [])
        self.assertFalse((self.venv / "compiled").exists())


if __name__ == "__main__":
    unittest.main()
