import argparse
import sys
from core.pr_social import PRSocialCore
from core.instagram_worker import InstagramWorker

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def main():
    parser = argparse.ArgumentParser(description="Nexie Core CLI — PR.social Sorter & IG Worker")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("login", help="Kunci sesi login PR.social di Chrome")
    sub.add_parser("status", help="Cek status wajib login PR.social & Instagram di Chrome")
    sub.add_parser("inspect", help="Inspeksi tombol filter ikon platform dan sampel tugas valid")

    scan_p = sub.add_parser("scan", help="Ambil dan sortir tugas aktif berdasarkan platform, jenis, dan bayaran")
    scan_p.add_argument("--platform", type=str, default="", help="Filter platform (instagram, tiktok, x, youtube, telegram, discord, bluesky, max)")
    scan_p.add_argument("--jenis", type=str, default="", help="Filter jenis tugas (follow, join, like, comment, share, view)")
    scan_p.add_argument("--sort", type=str, default="highest", choices=["highest", "newest"], help="Urutan: highest / newest")

    sub.add_parser("mytasks", help="Ambil statistik pendapatan & riwayat aktivitas dari pr.social/my-tasks")

    run_p = sub.add_parser("run", help="Jalankan eksekusi task Instagram dari PR.social")
    run_p.add_argument("--limit", type=int, default=3, help="Jumlah maksimal task Instagram yang dijalankan")
    run_p.add_argument("--jenis", type=str, default="", help="Filter jenis task (follow / like)")
    run_p.add_argument("--sort", type=str, default="highest", choices=["highest", "newest"], help="Urutan bayaran")

    args = parser.parse_args()
    bot = PRSocialCore()

    if args.command == "login":
        bot.login_interactive()
        return

    if args.command == "status":
        worker = InstagramWorker()
        st = worker.check_sessions()
        print("\n=== STATUS SESI PLATFORM (CHROME AKTIF) ===")
        print(f"  PR.social : {'TERHUBUNG' if st['pr_logged_in'] else 'WAJIB LOGIN'}")
        print(f"  Instagram : {'TERHUBUNG' if st['ig_logged_in'] else 'WAJIB LOGIN'}")
        print(f"  Siap Run  : {'YA' if st['ready'] else 'TERKUNCI (Login keduanya dulu)'}")
        return

    if args.command == "inspect":
        info = bot.inspect_dom()
        print(f"\nURL Aktif : {info.get('url')}")
        print("=== TOMBOL FILTER ATAS ===")
        for fb in info.get("filter_buttons", []):
            print(f"  #{fb['idx']:02d} text='{fb['text']}' svg={fb['svgs']}")
        print("\n=== SAMPEL BARIS TUGAS VALID ===")
        for idx, row in enumerate(info.get("sample_tasks", []), start=1):
            print(f"  #{idx} {row['text'][:95]} | svg={row['svgs']}")
        return

    if args.command == "scan":
        data = bot.fetch_and_sort_tasks(
            platform_filter=args.platform,
            task_type=args.jenis,
            sort_by=args.sort,
        )
        if not data.get("ok"):
            print(f"[ERROR] {data.get('error')}")
            sys.exit(1)

        grouped = data.get("grouped", {})
        print(f"\n=== HASIL SCAN PR.SOCIAL ({data['scanned_at']}) | URUTAN: {args.sort.upper()} ===")
        if data.get("filter_applied"):
            print(f"Filter aktif: {data['filter_applied']}")
        print(f"Total tugas terbaca: {data['total']}\n")

        for plat, items in sorted(grouped.items(), key=lambda x: len(x[1]), reverse=True):
            print(f"  - {plat:<14} : {len(items)} tugas")

        print("\n=== RINCIAN TUGAS TERSORTIR ===")
        for t in data.get("tasks", [])[:25]:
            print(f"  ${t['payout_usd']:.4f} | [{t['platform']}] [{t['action']}] {t['summary'][:78]}")
        return

    if args.command == "mytasks":
        res = bot.fetch_my_tasks()
        if not res.get("ok"):
            print(f"[ERROR] {res.get('error')}")
            sys.exit(1)

        s = res["summary"]
        st = s["status"]
        print(f"\n=== STATISTIK TUGAS SAYA ({res['fetched_at']}) ===")
        print(f"  Hari ini         : {s['hari_ini']['usd']} ({s['hari_ini']['tasks']} tugas)")
        print(f"  30 hari terakhir : {s['tiga_puluh_hari']['usd']} ({s['tiga_puluh_hari']['tasks']} tugas)")
        print(f"  Sepanjang waktu  : {s['sepanjang_waktu']['usd']} ({s['sepanjang_waktu']['tasks']} tugas)")
        print("\n=== STATUS PENINJAUAN ===")
        print(f"  Dikerjakan: {st['sedang_dikerjakan']} | Ditinjau: {st['sedang_ditinjau']} | Ditolak: {st['ditolak']} | Dibayar: {st['dibayar']}")

        if res["recent_activity"]:
            print("\n=== AKTIVITAS TERBARU ===")
            for act in res["recent_activity"][:10]:
                print(f"  [{act['platform']}] {act['detail']}")
        return

    if args.command == "run":
        worker = InstagramWorker()
        res = worker.run_batch(limit=args.limit, task_type=args.jenis, sort_by=args.sort)
        if not res.get("ok"):
            print(f"[ERROR] {res.get('error')}")
            sys.exit(1)
        print(f"\n[SELESAI] Berhasil: {res['completed']} tugas | Estimasi pendapatan: ${res['earned_usd']:.4f}")


if __name__ == "__main__":
    main()