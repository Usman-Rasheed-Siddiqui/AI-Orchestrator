import tempfile
import unittest
from pathlib import Path

from orchestrator.files import Workspace


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.space = Workspace(Path(self.temp.name) / "project")

    def tearDown(self):
        self.temp.cleanup()

    def test_write_and_read(self):
        self.space.write("src/app.py", "print(1)\n")
        self.assertEqual(self.space.read("src/app.py"), "print(1)\n")
        self.assertEqual(self.space.list(), ["src/app.py"])

    def test_refuses_paths_outside_and_secrets(self):
        for name in ["../x.py", "a/../../x.py", "/etc/passwd", "C:/x.py", "..\\x.py",
                     ".env", "sub/.env.local", ".git/config", "key.pem", ".", ""]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.space.write(name, "bad")

    def test_refuses_home_folder(self):
        with self.assertRaises(ValueError):
            Workspace(Path.home())


if __name__ == "__main__":
    unittest.main()
