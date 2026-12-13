import json
import os
import random
import re
import time
from datetime import datetime
from playwright.sync_api import sync_playwright
from core.pr_social import PRSocialCore, CDP_URL, BASE_DIR

EXEC_LOG_FILE = os.path.join(BASE_DIR, "data", "execution_log.json")


class InstagramWorker:
    def __init__(self, delay_min: int = 10, delay_max: int = 16):
        self.pr_core = PRSocialCore()
        self.delay_min = max(5, delay_min)
        self.delay_max = max(self.delay_min, delay_max)
        os.makedirs(os.path.dirname(EXEC_LOG_FILE), exist_ok=True)

    def _append_log(self, level: str, badge: str, title: str, detail: str, payout_usd: float = 0.0):
        entry = {
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "level": level,
            "badge": badge,
            "title": title,
            "detail": detail,
            "payout_usd": payout_usd,
        }
        logs = []
        if os.path.exists(EXEC_LOG_FILE):
            try:
                logs = json.load(open(EXEC_LOG_FILE, "r", encoding="utf-8"))
            except Exception:
                logs = []
        logs.insert(0, entry)
        with open(EXEC_LOG_FILE, "w", encoding="utf-8") as f:
            json.dump(logs[:300], f, indent=2, ensure_ascii=False)
        print(f"[{entry['time'][11:]}] [{badge}] {title} — {detail}")

    @staticmethod
    def _is_instagram_logged_in(context) -> bool:
        cookies = context.cookies()
        return any(
            "instagram.com" in c.get("domain", "") and c.get("name") == "sessionid" and bool(c.get("value"))
            for c in cookies
        )

    def check_sessions(self) -> dict:
        """Memastikan PR.social dan Instagram sama-sama sudah login di Chrome aktif."""
        self.pr_core._ensure_real_chrome()
        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(CDP_URL)
            try:
                context = browser.contexts[0]
                ig_ok = self._is_instagram_logged_in(context)
                pr_page = self.pr_core._get_pr_page(context, "https://pr.social/tasks")
                pr_ok = "/login" not in pr_page.url.lower()
                return {
                    "pr_logged_in": pr_ok,
                    "ig_logged_in": ig_ok,
                    "ready": pr_ok and ig_ok,
                }
            finally:
                try:
                    browser.close()
                except Exception:
                    pass

    @staticmethod
    def _close_any_pr_modal(pr_page):
        """Menutup popup/modal tugas di PR.social agar kartu berikutnya tidak terhalang."""
        try:
            pr_page.keyboard.press("Escape")
            pr_page.wait_for_timeout(350)
            pr_page.evaluate(
                """() => {
                    const dialogs = document.querySelectorAll('[role="dialog"], [data-state="open"]');
                    if (!dialogs.length) return;
                    const closeBtn = Array.from(document.querySelectorAll('[role="dialog"] button, button[aria-label*="close" i], button[aria-label*="tutup" i]'))
                        .find(b => {
                            const t = (b.innerText || '').trim().toLowerCase();
                            return t === '×' || t === 'x' || t === 'tutup' || t === 'close' || b.querySelector('svg');
                        });
                    if (closeBtn) closeBtn.click();
                }"""
            )
            pr_page.wait_for_timeout(450)
        except Exception:
            pass

    @staticmethod
    def _execute_ig_action(ig_page, action: str, max_wait_sec: int = 14) -> str:
        """Menunggu profil/postingan IG selesai dimuat lalu menekan Follow atau Like."""
        deadline = time.time() + max_wait_sec
        while time.time() < deadline:
            res = ig_page.evaluate(
                """(act) => {
                    const bodyLow = (document.body.innerText || '').toLowerCase();
                    if (bodyLow.includes("sorry, this page isn't available") || bodyLow.includes("halaman ini tidak tersedia")) {
                        return 'unavailable';
                    }

                    const root = document.querySelector('header, main') || document.body;
                    const clickables = Array.from(root.querySelectorAll('button, div[role="button"], a[role="button"]'));

                    if (act === 'Follow') {
                        for (const el of clickables) {
                            const rect = el.getBoundingClientRect();
                            if (rect.width === 0 || rect.height === 0) continue;
                            const raw = (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                            if (raw === 'follow' || raw === 'ikuti' || raw === 'follow back' || raw === 'ikuti balik') {
                                el.scrollIntoView({ block: 'center' });
                                el.click();
                                return 'clicked';
                            }
                            if (raw === 'following' || raw === 'mengikuti' || raw === 'requested' || raw === 'diminta') {
                                return 'already';
                            }
                        }
                    } else if (act === 'Like') {
                        const likeSvg = document.querySelector('section svg[aria-label="Like"], section svg[aria-label="Suka"], article svg[aria-label="Like"], article svg[aria-label="Suka"]');
                        if (likeSvg) {
                            const btn = likeSvg.closest('button, div[role="button"]') || likeSvg.parentElement;
                            if (btn) {
                                btn.click();
                                return 'clicked';
                            }
                        }
                        if (document.querySelector('svg[aria-label="Unlike"], svg[aria-label="Batal Suka"]')) {
                            return 'already';
                        }
                    }
                    return 'loading';
                }""",
                action,
            )
            if res in ("clicked", "already", "unavailable"):
                return res
            time.sleep(0.7)
        return "not_found"

    def run_batch(self, limit: int = 3, task_type: str = "", sort_by: str = "highest") -> dict:
        """Menjalankan sejumlah tugas Instagram dari PR.social secara berurutan."""
        status = self.check_sessions()
        if not status["pr_logged_in"]:
            self._append_log("ER", "LOCKED", "PR.social belum login", "Jalankan: python main.py login")
            return {"ok": False, "error": "PR.social belum login"}
        if not status["ig_logged_in"]:
            self._append_log("ER", "LOCKED", "Instagram belum login", "Buka instagram.com di jendela Chrome tersebut dan login dulu.")
            return {"ok": False, "error": "Instagram belum login di Chrome"}

        self.pr_core._ensure_real_chrome()
        done_count = 0
        total_earned = 0.0
        skipped_texts = set()

        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(CDP_URL)
            try:
                context = browser.contexts[0]
                pr_page = self.pr_core._get_pr_page(context, "https://pr.social/tasks")
                pr_page.bring_to_front()

                # Muat ulang /tasks dari kondisi netral lalu aktifkan filter Instagram tepat satu kali
                pr_page.goto("https://pr.social/tasks", wait_until="domcontentloaded", timeout=0)
                pr_page.wait_for_timeout(2500)
                self.pr_core._apply_native_filters(
                    pr_page,
                    platform_filter="instagram",
                    task_type=task_type,
                    sort_by=sort_by,
                )

                for step in range(1, limit + 1):
                    self._close_any_pr_modal(pr_page)

                    clicked_task = pr_page.evaluate(
                        """({ wantedType, skipped }) => {
                            const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
                            let node;
                            const seen = new Set();

                            while ((node = walker.nextNode())) {
                                if (!/tersisa|remaining/i.test(node.nodeValue || '')) continue;
                                let box = node.parentElement;
                                for (let i = 0; i < 7 && box && box.parentElement; i++) {
                                    const t = (box.innerText || '').replace(/\\s+/g, ' ').trim();
                                    if (t.includes('$') && /ikuti|follow|suka|like|komentar|comment/i.test(t) && t.length <= 340) break;
                                    box = box.parentElement;
                                }
                                if (!box || seen.has(box)) continue;
                                seen.add(box);

                                const text = (box.innerText || '').replace(/\\s+/g, ' ').trim();
                                if (skipped.includes(text)) continue;

                                const svgs = Array.from(box.querySelectorAll('svg path'))
                                    .map(p => (p.getAttribute('d') || '').toLowerCase()).join(' ');
                                const isIg = /instagram/i.test(text) || svgs.includes('m12 2.163') || svgs.includes('m16 11.37');
                                if (!isIg) continue;

                                const isFollow = /ikuti|follow/i.test(text);
                                const isLike = /suka|like/i.test(text);
                                if (wantedType === 'follow' && !isFollow) continue;
                                if (wantedType === 'like' && !isLike) continue;
                                if (!isFollow && !isLike) continue;

                                const innerBtn = box.querySelector('a[href], button, [role="button"]');
                                const clickTarget = innerBtn || box;
                                clickTarget.scrollIntoView({ block: 'center' });
                                clickTarget.click();

                                return {
                                    found: true,
                                    text,
                                    action: isLike ? 'Like' : 'Follow'
                                };
                            }
                            return { found: false };
                        }""",
                        {"wantedType": task_type.lower().strip(), "skipped": list(skipped_texts)},
                    )

                    if not clicked_task.get("found"):
                        self._append_log("SYS", "EMPTY", "Antrean task Instagram kosong", "Tidak ada task IG tersisa saat ini.")
                        break

                    summary = clicked_task["text"]
                    action = clicked_task["action"]
                    m_usd = re.search(r"\$\s*(\d+(?:\.\d+)?)", summary)
                    payout = float(m_usd.group(1)) if m_usd else 0.0
                    m_user = re.search(r"@([A-Za-z0-9._]+)", summary)
                    target_username = m_user.group(1) if m_user else ""

                    # Jika muncul modal detail di PR.social, klik tautan/tombol buka di dalam modal
                    pr_page.wait_for_timeout(1200)
                    if not any("instagram.com" in p.url.lower() for p in context.pages):
                        pr_page.evaluate(
                            """() => {
                                const igLink = document.querySelector('[role="dialog"] a[href*="instagram.com"], a[href*="instagram.com"]');
                                if (igLink) {
                                    igLink.click();
                                    return true;
                                }
                                const modalBtns = Array.from(document.querySelectorAll('[role="dialog"] button, [role="dialog"] a, button, a'));
                                const goBtn = modalBtns.find(b => {
                                    const rect = b.getBoundingClientRect();
                                    if (rect.width === 0 || rect.height === 0) return false;
                                    const t = (b.innerText || '').trim().toLowerCase();
                                    return ['buka', 'mulai', 'open', 'start', 'buka tautan', 'kerjakan', 'lanjutkan'].includes(t);
                                });
                                if (goBtn) {
                                    goBtn.click();
                                    return true;
                                }
                                return false;
                            }"""
                        )

                    ig_page = None
                    for _ in range(14):
                        ig_page = next((p for p in context.pages if "instagram.com" in p.url.lower()), None)
                        if ig_page is not None:
                            break
                        time.sleep(0.4)

                    # Fallback: jika modal PR.social sudah terbuka tapi tab IG belum muncul, buka profil @username langsung
                    if ig_page is None and target_username and action == "Follow":
                        ig_page = context.new_page()
                        ig_page.goto(f"https://www.instagram.com/{target_username}/", wait_until="domcontentloaded", timeout=0)

                    if ig_page is None:
                        skipped_texts.add(summary)
                        self._close_any_pr_modal(pr_page)
                        self._append_log("ER", "SKIP", "Tab Instagram tidak terbuka", summary[:80])
                        continue

                    ig_page.bring_to_front()
                    ig_result = self._execute_ig_action(ig_page, action, max_wait_sec=14)

                    ig_page.wait_for_timeout(2200)
                    try:
                        ig_page.close()
                    except Exception:
                        pass

                    pr_page.bring_to_front()
                    pr_page.wait_for_timeout(1200)

                    # Klik tombol Verifikasi / Periksa di PR.social lalu tutup modal
                    verified = pr_page.evaluate(
                        """() => {
                            const btns = Array.from(document.querySelectorAll('[role="dialog"] button, [role="dialog"] a, button, a'));
                            for (const b of btns) {
                                const rect = b.getBoundingClientRect();
                                if (rect.width === 0 || rect.height === 0) continue;
                                const t = (b.innerText || '').trim().toLowerCase();
                                if (['periksa', 'verifikasi', 'cek', 'verify', 'check', 'klaim', 'claim'].includes(t)) {
                                    b.click();
                                    return t;
                                }
                            }
                            return '';
                        }"""
                    )
                    pr_page.wait_for_timeout(1200)
                    self._close_any_pr_modal(pr_page)

                    if ig_result in ("clicked", "already"):
                        done_count += 1
                        total_earned += payout
                        skipped_texts.add(summary)
                        wait_s = random.randint(self.delay_min, self.delay_max)
                        self._append_log(
                            "OK",
                            "+1",
                            f"{action} IG ({ig_result}) | Verify='{verified or 'auto'}'",
                            f"{summary[:62]} • Jeda {wait_s}s",
                            payout_usd=payout,
                        )
                        if step < limit:
                            time.sleep(wait_s)
                    else:
                        skipped_texts.add(summary)
                        self._append_log("ER", "SKIP", f"Status IG: {ig_result}", summary[:75])
                        time.sleep(3)

                return {"ok": True, "completed": done_count, "earned_usd": round(total_earned, 4)}
            finally:
                try:
                    browser.close()
                except Exception:
                    pass