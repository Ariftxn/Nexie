import json
import os
import re
import socket
import subprocess
import time
from datetime import datetime
from playwright.sync_api import sync_playwright

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PROFILE_DIR = os.path.join(BASE_DIR, "data", "chrome_real")
TASKS_CACHE = os.path.join(BASE_DIR, "data", "last_tasks.json")
MY_TASKS_CACHE = os.path.join(BASE_DIR, "data", "my_tasks.json")
DOM_DEBUG_CACHE = os.path.join(BASE_DIR, "data", "dom_debug.json")
CDP_PORT = 9222
CDP_URL = f"http://127.0.0.1:{CDP_PORT}"

PLATFORM_RULES = [
    ("Instagram", ("instagram", "insta", "m12 2.163", "m16 11.37", "m7.8 2h8.4", "m12 2.2c3.2")),
    ("TikTok", ("tiktok", "m19.59 6.69", "m12.525.02", "m9 12a4")),
    ("X / Twitter", ("twitter", "x.com", "tweet", "retweet", "m18.244 2.25", "m18.901 1.153")),
    ("YouTube", ("youtube", "youtu.be", "m23.498 6.186", "m21.582 6.186")),
    ("Telegram", ("telegram", "t.me", "m11.944 0a12", "m20.665 3.717", "m22 2l11 13")),
    ("Discord", ("discord", "m20.317 4.37")),
    ("Bluesky", ("bluesky", "bsky", "m12 10.8c-1.087")),
    ("MAX", ("di max", "max.ru", "messenger max", "m12 1c5.925 1 1 5.925")),
    ("Threads", ("threads", "m12.186 24")),
    ("VK", ("vk.com", "vkontakte")),
]


class PRSocialCore:
    def __init__(self, headless: bool = False):
        self.headless = headless
        os.makedirs(PROFILE_DIR, exist_ok=True)

    @staticmethod
    def _is_cdp_open() -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            return s.connect_ex(("127.0.0.1", CDP_PORT)) == 0

    @staticmethod
    def _find_chrome_exe() -> str:
        candidates = [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            os.path.join(os.path.expanduser("~"), "AppData", "Local", "Google", "Chrome", "Application", "chrome.exe"),
        ]
        for path in candidates:
            if os.path.exists(path):
                return path
        raise RuntimeError("File chrome.exe tidak ditemukan di Windows.")

    def _ensure_real_chrome(self):
        if self._is_cdp_open():
            return
        chrome_exe = self._find_chrome_exe()
        subprocess.Popen([
            chrome_exe,
            f"--remote-debugging-port={CDP_PORT}",
            f"--user-data-dir={PROFILE_DIR}",
            "--no-first-run",
            "--no-default-browser-check",
        ])
        for _ in range(30):
            if self._is_cdp_open():
                time.sleep(1.0)
                return
            time.sleep(0.5)
        raise RuntimeError("Gagal menyambung ke Chrome di port 9222.")

    def _get_pr_page(self, context, target_url: str):
        page = next((p for p in context.pages if "pr.social" in p.url.lower()), None)
        if page is None:
            page = context.new_page()
            page.goto(target_url, wait_until="domcontentloaded", timeout=0)
        elif target_url.split("pr.social")[1] not in page.url.lower():
            page.goto(target_url, wait_until="domcontentloaded", timeout=0)
        page.wait_for_timeout(2500)
        return page

    def login_interactive(self) -> bool:
        """Membuka Chrome asli dan mendeteksi sesi aktif PR.social."""
        self._ensure_real_chrome()
        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(CDP_URL)
            try:
                context = browser.contexts[0]
                context.set_default_timeout(0)
                context.set_default_navigation_timeout(0)

                page = next((p for p in context.pages if "pr.social" in p.url.lower()), None)
                if page is None:
                    page = context.new_page()
                    page.goto("https://pr.social/dashboard", wait_until="domcontentloaded", timeout=0)

                page.bring_to_front()
                print("[INFO] Chrome asli terbuka. Silakan login PR.social kalau belum masuk...")

                while True:
                    if page.is_closed():
                        print("[INFO] Tab PR.social ditutup.")
                        return False
                    urls = [pg.url.lower() for pg in context.pages]
                    active = next((u for u in urls if any(x in u for x in ("/dashboard", "/tasks", "/my-tasks", "/earn"))), "")
                    if active and "/login" not in active:
                        print(f"[OK] Sesi PR.social terdeteksi ({active})!")
                        return True
                    time.sleep(1.2)
            finally:
                try:
                    browser.close()
                except Exception:
                    pass

    @staticmethod
    def detect_platform(signature: str) -> str:
        low = signature.lower()
        for platform_name, keywords in PLATFORM_RULES:
            if any(k in low for k in keywords):
                return platform_name
        return "Other"

    @staticmethod
    def detect_action(text: str) -> str:
        low = text.lower()
        if any(k in low for k in ("ikuti", "follow", "berlangganan", "subscribe")):
            return "Follow"
        if any(k in low for k in ("gabung", "join")):
            return "Join"
        if any(k in low for k in ("suka", "like")):
            return "Like"
        if any(k in low for k in ("komentar", "comment")):
            return "Comment"
        if any(k in low for k in ("bagikan", "repost", "retweet", "share")):
            return "Share"
        if any(k in low for k in ("tonton", "jelajah", "view", "watch")):
            return "View"
        return "Other"

    def inspect_dom(self) -> dict:
        """Menampilkan tombol filter ikon platform, dropdown Jenis/Urutan, dan baris tugas valid."""
        self._ensure_real_chrome()
        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(CDP_URL)
            try:
                context = browser.contexts[0]
                page = self._get_pr_page(context, "https://pr.social/tasks")

                info = page.evaluate(
                    """() => {
                        const filterButtons = [];
                        document.querySelectorAll('button, [role="button"]').forEach((el, idx) => {
                            const rect = el.getBoundingClientRect();
                            if (rect.width === 0 || rect.height === 0 || rect.top > 380) return;
                            const txt = (el.innerText || el.getAttribute('aria-label') || el.getAttribute('title') || '').replace(/\\s+/g, ' ').trim();
                            const svgs = Array.from(el.querySelectorAll('svg')).map(s =>
                                Array.from(s.querySelectorAll('path')).map(p => (p.getAttribute('d') || '').slice(0, 36)).join(' | ')
                            );
                            const imgs = Array.from(el.querySelectorAll('img')).map(i => `${i.alt || ''} ${i.src || ''}`.trim());
                            filterButtons.push({ idx, text: txt.slice(0, 45), svgs, imgs });
                        });

                        const validRows = [];
                        const seen = new Set();
                        const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
                        let node;
                        while ((node = walker.nextNode())) {
                            if (!/tersisa|remaining/i.test(node.nodeValue || '')) continue;
                            let box = node.parentElement;
                            for (let i = 0; i < 6 && box && box.parentElement; i++) {
                                const t = (box.innerText || '').replace(/\\s+/g, ' ').trim();
                                if (t.includes('$') && t.length >= 15 && t.length <= 320) break;
                                box = box.parentElement;
                            }
                            if (!box || seen.has(box)) continue;
                            seen.add(box);
                            validRows.push({
                                text: (box.innerText || '').replace(/\\s+/g, ' ').trim(),
                                svgs: Array.from(box.querySelectorAll('svg')).map(s =>
                                    Array.from(s.querySelectorAll('path')).map(p => (p.getAttribute('d') || '').slice(0, 36)).join(' | ')
                                )
                            });
                        }

                        return {
                            url: location.href,
                            filter_buttons: filterButtons,
                            sample_tasks: validRows.slice(0, 6)
                        };
                    }"""
                )

                with open(DOM_DEBUG_CACHE, "w", encoding="utf-8") as f:
                    json.dump(info, f, indent=2, ensure_ascii=False)
                return info
            finally:
                try:
                    browser.close()
                except Exception:
                    pass

    def _apply_native_filters(self, page, platform_filter: str = "", task_type: str = "", sort_by: str = "") -> str:
        """Mengklik ikon platform (termasuk membuka '+19' bila perlu) serta dropdown Jenis dan Urutan."""
        status_note = []

        if platform_filter:
            target_keywords = []
            for pname, kws in PLATFORM_RULES:
                if platform_filter.lower() in pname.lower():
                    target_keywords = list(kws) + [pname.lower()]
                    break
            if not target_keywords:
                target_keywords = [platform_filter.lower()]

            def try_click_platform():
                return page.evaluate(
                    """(kws) => {
                        const btns = Array.from(document.querySelectorAll('button, [role="button"]'));
                        for (const el of btns) {
                            const rect = el.getBoundingClientRect();
                            if (rect.width === 0 || rect.height === 0 || rect.top > 520) continue;
                            const sig = [
                                el.innerText || '',
                                el.getAttribute('aria-label') || '',
                                el.getAttribute('title') || '',
                                Array.from(el.querySelectorAll('img')).map(i => `${i.alt} ${i.src}`).join(' '),
                                Array.from(el.querySelectorAll('svg path')).map(p => p.getAttribute('d') || '').join(' ')
                            ].join(' ').toLowerCase();

                            if (kws.some(k => sig.includes(k))) {
                                el.click();
                                return true;
                            }
                        }
                        return false;
                    }""",
                    target_keywords,
                )

            clicked_plat = try_click_platform()
            if not clicked_plat:
                expanded = page.evaluate(
                    """() => {
                        const moreBtn = Array.from(document.querySelectorAll('button, [role="button"]'))
                            .find(b => /^\\+\\d+$/.test((b.innerText || '').trim()));
                        if (moreBtn) {
                            moreBtn.click();
                            return true;
                        }
                        return false;
                    }"""
                )
                if expanded:
                    page.wait_for_timeout(700)
                    clicked_plat = try_click_platform()

            if clicked_plat:
                status_note.append(f"Filter ikon {platform_filter} diklik")
                page.wait_for_timeout(1800)

        if task_type:
            type_map = {"follow": "ikuti", "join": "gabung", "like": "suka", "comment": "komentar", "view": "jelajah"}
            wanted_id = type_map.get(task_type.lower(), task_type.lower())
            clicked_type = page.evaluate(
                """() => {
                    const triggers = Array.from(document.querySelectorAll('button, [role="combobox"], [role="button"]'));
                    const jenisBtn = triggers.find(b => /jenis/i.test(b.innerText || '') && b.getBoundingClientRect().top < 460);
                    if (jenisBtn) jenisBtn.click();
                    return !!jenisBtn;
                }"""
            )
            if clicked_type:
                page.wait_for_timeout(600)
                page.evaluate(
                    """(wanted) => {
                        const opts = Array.from(document.querySelectorAll('[role="option"], [role="menuitem"], li, button'));
                        const match = opts.find(o => (o.innerText || '').toLowerCase().includes(wanted) && !/jenis/i.test(o.innerText || ''));
                        if (match) match.click();
                    }""",
                    wanted_id,
                )
                status_note.append(f"Jenis: {wanted_id}")
                page.wait_for_timeout(1500)

        if sort_by:
            wanted_sort = "tinggi" if sort_by == "highest" else "baru"
            clicked_sort = page.evaluate(
                """() => {
                    const triggers = Array.from(document.querySelectorAll('button, [role="combobox"], [role="button"]'));
                    const urutanBtn = triggers.find(b => /urutkan|tinggi|baru/i.test(b.innerText || '') && b.getBoundingClientRect().top < 460);
                    if (urutanBtn) urutanBtn.click();
                    return !!urutanBtn;
                }"""
            )
            if clicked_sort:
                page.wait_for_timeout(600)
                page.evaluate(
                    """(kw) => {
                        const opts = Array.from(document.querySelectorAll('[role="option"], [role="menuitem"], li, button'));
                        const match = opts.find(o => (o.innerText || '').toLowerCase().includes(kw));
                        if (match) match.click();
                    }""",
                    wanted_sort,
                )
                status_note.append(f"Urutan: {wanted_sort}")
                page.wait_for_timeout(1500)

        return " | ".join(status_note)

    def fetch_and_sort_tasks(self, platform_filter: str = "", task_type: str = "", sort_by: str = "highest") -> dict:
        """Mengambil baris tugas aktif (bertanda 'tersisa'), mendeteksi platform & aksi, dan menyortir."""
        self._ensure_real_chrome()
        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(CDP_URL)
            try:
                context = browser.contexts[0]
                page = self._get_pr_page(context, "https://pr.social/tasks")

                if "/login" in page.url.lower():
                    return {"ok": False, "error": "Belum login PR.social. Jalankan: python main.py login", "grouped": {}, "total": 0}

                filter_applied = self._apply_native_filters(page, platform_filter=platform_filter, task_type=task_type, sort_by=sort_by)

                raw_rows = page.evaluate(
                    """() => {
                        const rows = [];
                        const seen = new Set();
                        const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
                        let node;

                        while ((node = walker.nextNode())) {
                            const val = node.nodeValue || '';
                            if (!/tersisa|remaining/i.test(val)) continue;

                            let box = node.parentElement;
                            for (let i = 0; i < 6 && box && box.parentElement; i++) {
                                const t = (box.innerText || '').replace(/\\s+/g, ' ').trim();
                                if (t.includes('$') && t.length >= 15 && t.length <= 320) break;
                                box = box.parentElement;
                            }
                            if (!box || seen.has(box)) continue;
                            seen.add(box);

                            const text = (box.innerText || '').replace(/\\s+/g, ' ').trim();
                            const imgs = Array.from(box.querySelectorAll('img')).map(i => `${i.src} ${i.alt}`).join(' ');
                            const svgs = Array.from(box.querySelectorAll('svg path')).map(p => (p.getAttribute('d') || '').slice(0, 40)).join(' ');
                            const links = Array.from(box.querySelectorAll('a[href]')).map(a => a.href).join(' ');

                            rows.push({
                                text,
                                icon_sig: `${imgs} ${svgs} ${links}`,
                                href: (box.querySelector('a[href]')?.href || '')
                            });
                        }
                        return rows;
                    }"""
                )

                grouped = {}
                all_tasks = []

                for idx, r in enumerate(raw_rows, start=1):
                    text = r["text"]
                    money_match = re.search(r"\$\s*(\d+(?:\.\d+)?)", text)
                    payout = float(money_match.group(1)) if money_match else 0.0

                    platform = self.detect_platform(f"{text} {r['icon_sig']}")
                    action = self.detect_action(text)

                    if platform_filter and platform_filter.lower() not in platform.lower():
                        continue
                    if task_type and task_type.lower() not in action.lower():
                        continue

                    task_obj = {
                        "id": idx,
                        "platform": platform,
                        "action": action,
                        "payout_usd": payout,
                        "summary": text[:115],
                        "href": r["href"],
                    }
                    all_tasks.append(task_obj)
                    grouped.setdefault(platform, []).append(task_obj)

                if sort_by == "highest":
                    all_tasks.sort(key=lambda x: x["payout_usd"], reverse=True)
                    for plat in grouped:
                        grouped[plat].sort(key=lambda x: x["payout_usd"], reverse=True)

                result = {
                    "ok": True,
                    "scanned_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "filter_applied": filter_applied,
                    "sort_by": sort_by,
                    "total": len(all_tasks),
                    "grouped": grouped,
                    "tasks": all_tasks,
                }
                with open(TASKS_CACHE, "w", encoding="utf-8") as f:
                    json.dump(result, f, indent=2, ensure_ascii=False)
                return result
            finally:
                try:
                    browser.close()
                except Exception:
                    pass

    def fetch_my_tasks(self) -> dict:
        """Mengambil statistik pendapatan & riwayat aktivitas lengkap dari https://pr.social/my-tasks."""
        self._ensure_real_chrome()
        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(CDP_URL)
            try:
                context = browser.contexts[0]
                page = self._get_pr_page(context, "https://pr.social/my-tasks")

                if "/login" in page.url.lower():
                    return {"ok": False, "error": "Belum login PR.social. Jalankan: python main.py login"}

                body_text = page.evaluate("() => document.body.innerText || ''")

                def extract_period(label: str):
                    m = re.search(
                        rf"{re.escape(label)}\s*\n\s*\$([0-9.,]+)\s*\n\s*([0-9.,KkMm]+)\s*tugas",
                        body_text,
                        re.IGNORECASE,
                    )
                    if m:
                        return {"usd": f"${m.group(1)}", "tasks": m.group(2)}
                    return {"usd": "$0", "tasks": "0"}

                def extract_status(label: str):
                    m = re.search(rf"([0-9.,KkMm]+)\s*\n\s*{re.escape(label)}", body_text, re.IGNORECASE)
                    return m.group(1) if m else "0"

                summary = {
                    "hari_ini": extract_period("Hari ini"),
                    "tiga_puluh_hari": extract_period("30 hari terakhir"),
                    "sepanjang_waktu": extract_period("Sepanjang waktu"),
                    "status": {
                        "sedang_dikerjakan": extract_status("Sedang dikerjakan"),
                        "sedang_ditinjau": extract_status("Sedang ditinjau"),
                        "ditolak": extract_status("Ditolak"),
                        "dibayar": extract_status("Dibayar"),
                    },
                }

                history_raw = page.evaluate(
                    """() => {
                        const out = [];
                        const seen = new Set();
                        const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
                        let node;
                        while ((node = walker.nextNode())) {
                            if (!/[+-]\\s*\\$\\s*\\d+/.test(node.nodeValue || '')) continue;
                            let box = node.parentElement;
                            for (let i = 0; i < 7 && box && box.parentElement; i++) {
                                const t = (box.innerText || '').replace(/\\s+/g, ' ').trim();
                                if (/dibayar|ditolak|ditinjau|dikerjakan/i.test(t) && t.length >= 28 && t.length <= 280) break;
                                box = box.parentElement;
                            }
                            if (!box || seen.has(box)) continue;
                            seen.add(box);
                            const text = (box.innerText || '').replace(/\\s+/g, ' ').trim();
                            if (/hari ini|sepanjang waktu/i.test(text)) continue;
                            const svgs = Array.from(box.querySelectorAll('svg path')).map(p => (p.getAttribute('d') || '').slice(0, 40)).join(' ');
                            out.push({ text, svgs });
                        }
                        return out.slice(0, 30);
                    }"""
                )

                history = []
                for item in history_raw:
                    plat = self.detect_platform(f"{item['text']} {item['svgs']}")
                    history.append({"platform": plat, "detail": item["text"][:115]})

                result = {
                    "ok": True,
                    "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "summary": summary,
                    "recent_activity": history,
                }
                with open(MY_TASKS_CACHE, "w", encoding="utf-8") as f:
                    json.dump(result, f, indent=2, ensure_ascii=False)
                return result
            finally:
                try:
                    browser.close()
                except Exception:
                    pass