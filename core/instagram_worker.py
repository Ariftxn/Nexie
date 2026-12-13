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

        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(CDP_URL)
            try:
                context = browser.contexts[0]
                pr_page = self.pr_core._get_pr_page(context, "https://pr.social/tasks")
                pr_page.bring_to_front()

                for step in range(1, limit + 1):
                    self.pr_core._apply_native_filters(pr_page, platform_filter="instagram", task_type=task_type, sort_by=sort_by)

                    # Klik tugas Instagram pertama yang terlihat
                    clicked_task = pr_page.evaluate(
                        """(wantedType) => {
                            const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
                            let node;
                            const seen = new Set();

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

                                const text = (box.innerText || '').replace(/\\s+/g, ' ').trim();
                                if (!/instagram/i.test(text)) continue;

                                const isFollow = /ikuti|follow/i.test(text);
                                const isLike = /suka|like/i.test(text);
                                if (wantedType === 'follow' && !isFollow) continue;
                                if (wantedType === 'like' && !isLike) continue;
                                if (!isFollow && !isLike) continue;

                                const btn = box.querySelector('a[href], button');
                                if (btn) {
                                    btn.click();
                                    return {
                                        found: true,
                                        text,
                                        action: isLike ? 'Like' : 'Follow'
                                    };
                                }
                            }
                            return { found: false };
                        }""",
                        task_type.lower().strip(),
                    )

                    if not clicked_task.get("found"):
                        self._append_log("SYS", "EMPTY", "Antrean task Instagram kosong", "Tidak ada task IG tersisa saat ini.")
                        break

                    summary = clicked_task["text"]
                    action = clicked_task["action"]
                    m_usd = re.search(r"\$\s*(\d+(?:\.\d+)?)", summary)
                    payout = float(m_usd.group(1)) if m_usd else 0.0

                    # Tunggu tab Instagram terbuka
                    ig_page = None
                    for _ in range(16):
                        ig_page = next((p for p in context.pages if "instagram.com" in p.url.lower()), None)
                        if ig_page is not None:
                            break
                        time.sleep(0.5)

                    if ig_page is None:
                        self._append_log("ER", "SKIP", "Tab Instagram tidak terbuka", summary[:80])
                        continue

                    ig_page.bring_to_front()
                    ig_page.wait_for_timeout(3500)

                    # Eksekusi Follow atau Like di halaman Instagram
                    ig_result = ig_page.evaluate(
                        """(act) => {
                            if (act === 'Follow') {
                                for (const b of document.querySelectorAll('button')) {
                                    const t = (b.innerText || '').trim().toLowerCase();
                                    if (t === 'follow' || t === 'ikuti' || t === 'follow back') {
                                        b.click();
                                        return 'clicked';
                                    }
                                    if (t === 'following' || t === 'mengikuti' || t === 'requested') {
                                        return 'already';
                                    }
                                }
                            } else if (act === 'Like') {
                                for (const svg of document.querySelectorAll('svg[aria-label="Like"], svg[aria-label="Suka"]')) {
                                    const btn = svg.closest('button, div[role="button"]');
                                    if (btn) {
                                        btn.click();
                                        return 'clicked';
                                    }
                                }
                                if (document.querySelector('svg[aria-label="Unlike"], svg[aria-label="Batal Suka"]')) {
                                    return 'already';
                                }
                            }
                            return 'not_found';
                        }""",
                        action,
                    )

                    ig_page.wait_for_timeout(2000)
                    try:
                        ig_page.close()
                    except Exception:
                        pass

                    pr_page.bring_to_front()
                    pr_page.wait_for_timeout(1500)

                    # Klik tombol Verifikasi / Periksa di PR.social
                    verified = pr_page.evaluate(
                        """() => {
                            for (const b of document.querySelectorAll('button, a')) {
                                const t = (b.innerText || '').trim().toLowerCase();
                                if (['periksa', 'verifikasi', 'cek', 'verify', 'check'].includes(t)) {
                                    b.click();
                                    return true;
                                }
                            }
                            return false;
                        }"""
                    )

                    if ig_result in ("clicked", "already"):
                        done_count += 1
                        total_earned += payout
                        wait_s = random.randint(self.delay_min, self.delay_max)
                        self._append_log(
                            "OK",
                            "+1",
                            f"{action} IG ({ig_result}) | Verify={verified}",
                            f"{summary[:65]} • Jeda {wait_s}s",
                            payout_usd=payout,
                        )
                        if step < limit:
                            time.sleep(wait_s)
                    else:
                        self._append_log("ER", "SKIP", "Tombol Follow/Like tidak ketemu", summary[:75])
                        time.sleep(4)

                return {"ok": True, "completed": done_count, "earned_usd": round(total_earned, 4)}
            finally:
                try:
                    browser.close()
                except Exception:
                    pass