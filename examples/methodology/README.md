# Навчальне демо КОРПУСа

63 запитання за сімома темами з відкритими джерелами, межами відповіді та відмовою за відсутності збігу. Демо працює в браузері на статичних файлах. Вхідні ZIP, офлайн-випуск ідентифіковано в [IMPORT_SHA256SUMS.txt](IMPORT_SHA256SUMS.txt). Розпакований доказовий ZIP перевіряється за [SHA256SUMS.txt](SHA256SUMS.txt). Статичні файли з публічного ZIP збігаються з відповідною частиною доказового ZIP.

[Сценарій показу за 8 хвилин](ПОКАЗ.md).

З кореня репозиторію:

```sh
python3 -m http.server 8080 --bind 127.0.0.1 --directory examples/methodology/demo/docs
```

Відкрити `http://127.0.0.1:8080/`. Гілка `gh-pages` містить дерево `demo/docs` з перевіреного коміту. Коміт публікації вказує SHA джерела. Дані демо походять із 7 базових і 56 доданих навчальних карток, зв'язаних зі спостереженнями та хешами в `evidence/`.

Перевірка й повторна збірка з цієї теки:

```sh
sha256sum --strict -c SHA256SUMS.txt
python3 -B verification/structural.py
node --test verification/test.mjs
python3 -B verification/release.py /tmp/korpus-methodology-build
```

Повна повторна збірка використовує Google Chrome і Python Playwright. У вихідному каталозі є офлайн HTML. Перевірка Chrome проходить усі 63 карток через HTTP і без сервера.
