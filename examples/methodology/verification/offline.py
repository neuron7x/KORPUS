"""Render the verified Pages demo as a single offline HTML file."""
import base64
import hashlib
import html
import re
import sys
from pathlib import Path
from zipfile import ZipFile


def csp_hash(code):
    return "sha256-" + base64.b64encode(hashlib.sha256(code.encode("utf-8")).digest()).decode("ascii")


def build(path, destination):
    with ZipFile(path) as archive:
        def read(name):
            return archive.read("docs/" + name).decode("utf-8")

        page = read("index.html")
        css = read("style.css")
        corpus = read("corpus.mjs").replace("export ", "")
        app = re.sub(r"^import .*?;\n", "", read("app.mjs"), count=1)
        old = """  const response = await fetch('./data.json', {
    credentials: 'omit',
    referrerPolicy: 'no-referrer',
    signal: AbortSignal.timeout(8_000)
  });
  if (!response.ok) throw new Error('Дані недоступні');
  const corpus = prepareCorpus(await response.json());"""
        if old not in app:
            raise ValueError("online loader changed")
        data = read("data.json").strip().replace("<", "\\u003c")
        js = corpus + "\n" + app.replace(old, "  const corpus = prepareCorpus(" + data + ");")
    policy = ("default-src 'none'; base-uri 'none'; form-action 'none'; "
              "script-src '" + csp_hash(js) + "'; style-src '" + csp_hash(css) + "'")
    page = re.sub(r'(Content-Security-Policy" content=")[^"]*', lambda match: match[1] + html.escape(policy), page)
    page = page.replace('<link rel="stylesheet" href="./style.css">', '<style>' + css + '</style>')
    page = page.replace('<script type="module" src="./app.mjs"></script>', '<script type="module">' + js + '</script>')
    page = page.replace('<a class="brand" href="./">', '<a class="brand" href="">')
    destination.write_text(page, encoding="utf-8")


if __name__ == "__main__":
    build(Path(sys.argv[1]), Path(sys.argv[2]))
