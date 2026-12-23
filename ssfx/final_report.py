"""Generate two public, offline Russian reports. No network, dispatch or authority.

The caller supplies a publication-reviewed canonical journal, evidence snapshot
and technical audit. The index SHA identifies the index's declared base, not
independent verification of its links, media, live accounts or test results.
CLI: run from the checkout root in isolated POSIX CI; give three explicit
regular input files and an existing, exclusively controlled output directory.
"""

import argparse
from contextlib import contextmanager
from html import escape
import json
import os
from pathlib import Path
import re
import stat
import unicodedata

from .final_audit import validate_final_audit
from .hq_cli import source


FULL = "multibrain-full-report.html"
SHORT = "multibrain-short-summary.html"
MAX_JSON = 1024 * 1024
MAX_AUDIT = 120000
MAX_HTML = 8 * 1024 * 1024
_REPO = "https://github.com/nurislamtagirov444-wq/hydrac/"
_SEG = r"[A-Za-z0-9._-]{1,160}"
_PUBLIC_PATH = re.compile(
    r"(?:commit/[0-9a-f]{40}|(?:blob|tree)/" + _SEG + r"(?:/" + _SEG +
    r"){0,30}(?:#L[1-9][0-9]{0,19}(?:-L[1-9][0-9]{0,19})?)?"
    r"|(?:issues|pull)/[1-9][0-9]{0,19}(?:#issuecomment-[1-9][0-9]{0,19})?"
    r"|actions/runs/[1-9][0-9]{0,19}(?:/(?:job|attempts|artifacts)/[1-9][0-9]{0,19})?)\Z",
    re.ASCII,
)
_ROW = {"number", "short_title", "summary", "evidence", "visual_status", "visual", "limitations"}
_LINK = {"label", "url", "kind", "availability"}
_KINDS = {"source": "Источник", "ci": "CI", "artifact": "Артефакт",
          "receipt": "Квитанция", "other": "Ссылка"}
_AVAIL = {"verified_metadata": "метаданные проверены", "reported": "по отчёту"}
_IMPL = {"queued": "В очереди", "in_progress": "В работе", "delivered": "Передано",
         "documented": "Описано", "tested": "Протестировано", "blocked": "Заблокировано",
         "cancelled": "Отменено"}
_ACCEPT = {"accepted": "Полностью принято", "partial": "Частично",
           "not_accepted": "Не принято", "fixture_only": "Только тестовая среда",
           "pending": "Ожидает проверки", "report_delivered": "Передан отчёт",
           "not_verified": "Не подтверждено"}
_URL_IN_TEXT = re.compile(r"(?:[a-z][a-z0-9+.-]*://|www\.)[^\s<>\"']+", re.I)
_MAIL = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")
_SECRET = re.compile(
    r"(?i)(?:-----[A-Z ]*PRIVATE KEY-----|"
    r"\b(?:bearer|basic)\s+[A-Za-z0-9+/_.=-]{6,}|"
    r"(?:password|passwd|secret|token|cookie|api[_ -]?key|authorization|"
    r"account[_ -]?(?:id|alias)|пароль)\s*[=:]\s*\S|"
    r"\b(?:gh[pousr]_|github_pat_|sk-(?:proj-)?)[A-Za-z0-9_-]{9,})"
)
_PRIVATE_SEG = re.compile(
    r"(?i)^(?:\.env(?:\..*)?|\.git|\.ssh|private(?:[-_.].*)?|secret[s]?(?:[-_.].*)?"
    r"|credentials?(?:[-_.].*)?|tokens?(?:[-_.].*)?)$"
)
_CSS = """
:root{color-scheme:light;--ink:#172b38;--muted:#405968;--accent:#116059;
--paper:#f5f5ee;--line:#c3d0c9}*{box-sizing:border-box}html{background:var(--paper)}
body{margin:0;color:var(--ink);font:1rem/1.53 system-ui,sans-serif}
main,footer{max-width:76rem;margin:auto;padding:1.3rem clamp(1rem,4vw,3rem)}
header{border-top:.5rem solid #69b49b;background:#163f42;color:#fff}
.head{max-width:76rem;margin:auto;padding:clamp(1.5rem,5vw,4rem) clamp(1rem,4vw,3rem)}
h1{font-size:clamp(2rem,6vw,4rem);line-height:1.05;max-width:23ch;margin:.4rem 0 1rem}
h2{font-size:1.5rem;margin:1.5rem 0 .65rem}h3{margin:.25rem 0;font-size:1.18rem}
p{margin:.5rem 0}.eyebrow{letter-spacing:.11em;font-size:.81rem;font-weight:700}
.grid,.stats{display:grid;gap:1rem}.grid{grid-template-columns:repeat(auto-fit,minmax(min(100%,25rem),1fr))}
.stats{grid-template-columns:repeat(auto-fit,minmax(min(100%,10rem),1fr));gap:.55rem}
.stat,article,aside{border:1px solid var(--line);border-radius:.7rem;background:white;padding:1rem}
.stat strong{font-size:1.65rem;display:block;color:var(--accent)}
article{border-top:.25rem solid #59867c;overflow-wrap:anywhere;scroll-margin-top:1rem}
.small{color:var(--muted);font-size:.92rem}.tag{display:inline-block;padding:.12rem .45rem;
background:#e2eee7;color:#163f42;border-radius:.3rem;margin:.12rem .12rem .12rem 0}
a{color:#004e71;text-underline-offset:.18em}a:focus-visible{outline:3px solid #aa5700}
ul{padding-left:1.3rem;margin:.45rem 0}li{margin:.2rem 0}
nav a{display:inline-block;padding:.15rem .35rem}code{overflow-wrap:anywhere}
.audit{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit}.skip{position:absolute;left:-100vw}
.skip:focus{left:1rem;top:1rem;background:white;padding:.5rem}footer{color:var(--muted)}
@media print{html,body{background:white;color:black;font-size:10pt}header{color:black;background:white;
border-top:2pt solid black}.head,main,footer{padding:.4rem 0}.grid{display:block}
article,.stat{margin:.3rem 0}nav,.skip{display:none}a{color:black}
.audit{white-space:pre-wrap}h2,h3{break-after:avoid}}
"""


def _need(ok):
    if not ok:
        raise ValueError("Недопустимые или слишком большие данные отчёта")


def _text(value, size, multiline=False):
    _need(type(value) is str and 0 < len(value) <= size and value.strip())
    _need(len(value.encode("utf-8")) <= size)
    permitted = "\n\r\t" if multiline else ""
    _need(all(ch in permitted or unicodedata.category(ch) not in {"Cc", "Cf", "Cs"}
              for ch in value))
    # Defense in depth, not a general secret detector. Publication review
    # remains a host obligation. Structured approved links are rendered separately.
    lines = []
    in_key = False
    for raw in value.splitlines():
        if "-----BEGIN " in raw and "PRIVATE KEY-----" in raw:
            in_key = True
        if in_key or _SECRET.search(raw):
            if not lines or lines[-1] != "[Закрытые данные исключены]":
                lines.append("[Закрытые данные исключены]")
            if "-----END " in raw and "PRIVATE KEY-----" in raw:
                in_key = False
            continue
        lines.append(_MAIL.sub("[адрес исключён]", _URL_IN_TEXT.sub("[ссылка исключена]", raw)))
    return escape("\n".join(lines), quote=True)


def _url(value):
    _need(type(value) is str and len(value) <= 1024 and value.startswith(_REPO))
    path = value[len(_REPO):]
    _need(_PUBLIC_PATH.fullmatch(path) is not None)
    for seg in path.split("#", 1)[0].split("/"):
        _need(seg not in {".", ".."} and not _PRIVATE_SEG.fullmatch(seg))
    return escape(value, quote=True)


def _links(records, limit):
    _need(type(records) is list and len(records) <= limit)
    out = []
    for r in records:
        _need(type(r) is dict and r.keys() == _LINK)
        _need(type(r["kind"]) is str and r["kind"] in _KINDS)
        _need(type(r["availability"]) is str and r["availability"] in _AVAIL)
        label, url = _text(r["label"], 512), _url(r["url"])
        out.append(f'<li><a href="{url}">{label}</a> '
                   f'<span class="small">({_KINDS[r["kind"]]}, {_AVAIL[r["availability"]]})</span></li>')
    return out


def _index(value):
    _need(type(value) is dict and value.keys() == {"schema", "base_sha", "tasks"})
    _need(value["schema"] == "ssfx.z17.evidence.v1")
    _need(type(value["base_sha"]) is str and re.fullmatch(r"[a-f0-9]{40}", value["base_sha"]))
    _need(type(value["tasks"]) is list and len(value["tasks"]) == 17)
    result = []
    for n, r in enumerate(value["tasks"], 1):
        _need(type(r) is dict and r.keys() == _ROW)
        _need(type(r["number"]) is int and r["number"] == n)
        title, summary = _text(r["short_title"], 512), _text(r["summary"], 8192, True)
        refs = _links(r["evidence"], 64)
        visuals = _links(r["visual"], 64)
        _need((r["visual_status"] == "no_visual" and not visuals)
              or (r["visual_status"] == "artifact_link" and visuals))
        lim = r["limitations"]
        _need(type(lim) is list and len(lim) <= 32)
        limits = [_text(x, 4096, True) for x in lim]
        result.append((title, summary, refs, visuals, limits))
    return result


def _group(t):
    if t["implementation"] in {"blocked", "cancelled"}:
        return "blocked"
    return {"accepted": "accepted", "partial": "partial", "pending": "pending"}.get(
        t["acceptance"], "other")


def _next(t):
    if t["implementation"] == "blocked":
        return "Устранить указанную в журнале причину блокировки."
    if t["implementation"] == "cancelled":
        return "Не возобновлять без отдельного решения."
    return {
        "accepted": "Сохранить привязку результата к проверенной ревизии.",
        "partial": "Проверить оставшиеся ограничения перед полной приёмкой.",
        "fixture_only": "Отдельно подтвердить результат в разрешённой целевой среде.",
        "report_delivered": "Отделять передачу отчёта от приёмки работающей системы.",
        "pending": "Завершить проверку и обновить канонический журнал.",
        "not_accepted": "Уточнить недостающие доказательства до повторной приёмки.",
        "not_verified": "Получить отдельное подтверждение результата.",
    }[t["acceptance"]]


def _ul(items, empty):
    return "<ul>" + "".join(items) + "</ul>" if items else f'<p class="small">{empty}</p>'


def _card(t, idx, full):
    n = t["number"]
    title, summary, refs, visuals, limits = idx
    reported = "Отчёт передан" if t["reported"] else "Отчёт не передан"
    impl, acc = _IMPL[t["implementation"]], _ACCEPT[t["acceptance"]]
    buf = [f'<article id="z{n}" data-task="{n}"><span class="eyebrow">ЗАДАЧА {n:02}</span>',
           f"<h3>{title}</h3>", f'<p><span class="tag">Реализация: {impl}</span>'
           f'<span class="tag">Приёмка: {acc}</span></p><p class="small">{reported}</p>',
           f"<p>{summary}</p>"]
    if full:
        buf += [f'<p><b>В журнале:</b> {_text(t["title"], 1024)}</p>',
                f'<p><b>Что остаётся:</b> {_text(t["remaining"], 8192, True)}</p>']
    buf += ["<p><b>Доказательства</b></p>",
            _ul(refs, "Дополнительные ссылки в индексе не указаны.")]
    # The canonical links are included in both versions, even with an empty index;
    # neither a URL nor the metadata flag proves outcome or screenshot contents.
    journal_refs = [f'<li><a href="{_url(u)}">Запись журнала · {i}</a></li>'
                    for i, u in enumerate(t["evidence"], 1)]
    buf += ["<p><b>Ссылки канонического журнала</b></p>", _ul(journal_refs, "Нет ссылок.")]
    buf += ["<p><b>Визуальные материалы</b></p>",
            _ul(visuals, "Визуального подтверждения нет: ссылка на снимок или видео не представлена в индексе.")]
    if visuals:
        buf += ['<p class="small">Ссылка на артефакт не означает, что его содержимое просмотрено.</p>']
    if limits:
        buf += ["<p><b>Ограничения</b></p>", _ul([f"<li>{x}</li>" for x in limits], "")]
    buf += [f'<p><b>Дальше:</b> {_next(t)}</p>', "</article>"]
    return "".join(buf)


def _page(tasks, index, sha, journal_meta, audit, full):
    title = "Полный отчёт" if full else "Краткая сводка"
    meta = ("Доказательства, границы проверок и технический разбор по каждой задаче."
            if full else "Что сделано, что принято и где ещё нужна проверка.")
    counts = {k: 0 for k in ("accepted", "partial", "blocked", "pending", "other")}
    for task in tasks:
        counts[_group(task)] += 1
    reported = sum(t["reported"] for t in tasks)
    rows = (("accepted", "Принято полностью"), ("partial", "Частично"),
            ("blocked", "Заблокировано или отменено"), ("pending", "Ожидает приёмки"),
            ("other", "Иной итог без полной приёмки"))
    stats = "".join(f'<div class="stat"><strong>{counts[k]}</strong>{label}</div>'
                    for k, label in rows)
    cards = "".join(_card(t, ix, full) for t, ix in zip(tasks, index))
    nav = "".join(f'<a href="#z{n}">{n:02}</a>' for n in range(1, 18))
    tech = ('<section><h2>Технический аудит</h2><p class="small">Текст предоставлен '
            'для этой сборки. Статусы выше взяты только из журнала. '
            'Ссылки и распознанные закрытые данные из текста исключены.</p>'
            f'<aside class="audit">{audit}</aside></section>' if full else "")
    return f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{title} · Multibrain</title><style>{_CSS}</style></head>
<body><a class="skip" href="#main">К содержанию</a><header><div class="head">
<div class="eyebrow">MULTIBRAIN / ИТОГИ ПРОЕКТА</div><h1>{title}</h1><p>{meta}</p></div></header>
<main id="main"><section><h2>Итог по журналу</h2><p>Отчёты переданы: <b>{reported} из 17</b>.
Передача отчёта не означает полную приёмку.</p><div class="stats">{stats}</div>
<p class="small">Каждая задача входит в одну группу. Блокировка или отмена учитывается первой.
Количество задач не является числом работающих агентов или результатом нового прогона.</p></section>
<nav aria-label="Перейти к задаче"><h2>Задачи</h2>{nav}</nav><section aria-label="Результаты по задачам" class="grid">
{cards}</section>{tech}</main><footer>База индекса доказательств: <code>{sha}</code>.<br>
Ревизия канонического журнала (указана владельцем сборки): <code>{journal_meta["revision"]}</code>.<br>
Время наблюдения UTC (указано владельцем сборки): <code>{journal_meta["observed_at"]}</code>.<br>
Ревизия и время не проверялись независимо. Автономный снимок; ссылки открываются только по выбору читателя.</footer></body></html>"""


def render_reports(journal, evidence_index, technical_audit, *, expected_base,
                   journal_revision, observed_at):
    """Return two independent offline documents without I/O or current-time guesses."""
    try:
        validated = validate_final_audit(evidence_index, journal, expected_base=expected_base)
        # Shared D2 validation owns the strict index/visual and journal contract.
        tasks = journal["tasks"]
        journal_meta = source(journal_revision, observed_at)
        index = _index(evidence_index)
        audit = _text(technical_audit, MAX_AUDIT, True)
        for t in tasks:
            _need(t["implementation"] in _IMPL and t["acceptance"] in _ACCEPT)
            for u in t["evidence"]:
                _url(u)
        result = {name: _page(tasks, index, validated["source_base"], journal_meta, audit, full)
                  for name, full in ((FULL, True), (SHORT, False))}
        _need(all(len(s.encode("utf-8")) <= MAX_HTML for s in result.values()))
        return result
    except (ValueError, KeyError, TypeError, RecursionError, OverflowError, UnicodeError):
        raise ValueError("Некорректные данные отчёта") from None


def _parts(path):
    p = Path(path)
    if p.is_absolute():
        p = p.relative_to(Path.cwd())
    _need(".." not in p.parts)
    return p.parts


@contextmanager
def _directory(parts):
    # Descriptor-relative operations avoid following symlinks in path components.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(".", flags)
    try:
        for part in parts:
            nxt = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = nxt
        yield fd
    finally:
        os.close(fd)


def _read(path, cap):
    parts = _parts(path)
    _need(parts)
    with _directory(parts[:-1]) as parent:
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(fd)
            _need(stat.S_ISREG(st.st_mode) and 0 < st.st_size <= cap)
            raw = f.read(cap + 1)
            _need(0 < len(raw) <= cap)
    return raw.decode("utf-8")


def _json(raw):
    def pairs(items):
        obj = {}
        for k, v in items:
            _need(k not in obj)
            obj[k] = v
        return obj

    def bad(_):
        raise ValueError("Недопустимое число")

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=bad)


def _write(out_dir, reports):
    _need(reports.keys() == {FULL, SHORT})
    with _directory(_parts(out_dir)) as directory:
        created = []
        # Preflight both targets; O_EXCL remains authoritative for races.
        for name in (FULL, SHORT):
            try:
                os.stat(name, dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                continue
            raise ValueError("Выходной файл уже существует")
        try:
            for name in (FULL, SHORT):
                fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600, dir_fd=directory)
                created.append(name)
                with os.fdopen(fd, "wb") as stream:
                    stream.write(reports[name].encode("utf-8"))
        except BaseException:
            for name in reversed(created):
                os.unlink(name, dir_fd=directory)
            raise


def main(argv=None):
    parser = argparse.ArgumentParser(description="Собрать два автономных отчёта Multibrain.")
    for arg in ("journal", "evidence", "audit", "out-dir", "expected-base",
                "journal-revision", "observed-at"):
        parser.add_argument("--" + arg, required=True)
    opt = parser.parse_args(argv)
    try:
        reports = render_reports(_json(_read(opt.journal, MAX_JSON)),
                                 _json(_read(opt.evidence, MAX_JSON)),
                                 _read(opt.audit, MAX_AUDIT), expected_base=opt.expected_base,
                                 journal_revision=opt.journal_revision, observed_at=opt.observed_at)
        _write(opt.out_dir, reports)
    except (ValueError, OSError, UnicodeError, RecursionError, AttributeError, NotImplementedError):
        parser.exit(2, "Отчёты не созданы: проверьте входные данные и каталог вывода.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
