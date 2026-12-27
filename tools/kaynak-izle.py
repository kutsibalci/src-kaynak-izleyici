#!/usr/bin/env python3
"""Resmî kaynak izleyici (yalnız standart kütüphane, yapay zekâ yok).

Her gün:
1. Bankanın dayandığı mevzuatı madde madde önceki günle karşılaştırır.
2. Resmî Gazete'nin günlük içindekiler listesinde ilgili başlıkları arar.
Bulgu varsa kaynak-izleme/rapor.md yazılır, iş akışı bunu Issue'ya çevirir.
Banka KENDİLİĞİNDEN DEĞİŞMEZ: karar editöründür.
"""
import hashlib, html, json, os, re, time, urllib.request
from datetime import datetime, timedelta, timezone

KOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
DURUM = os.path.join(KOK, "kaynak-izleme", "durum.json")
RAPOR = os.path.join(KOK, "kaynak-izleme", "rapor.md")
YAYIN = os.environ["BANKA_ADRESI"]  # depo gizli ayarı
UA = {"User-Agent": "Mozilla/5.0 (kaynak-izleyici)"}

# ad, mevzuat.gov.tr (tür, no, tertip), sorunun 'source' alanında aranan ifade
MEVZUAT = [
    ("2918 sayılı Karayolları Trafik Kanunu", (1, 2918, 5), "2918 sayılı"),
    ("4925 sayılı Karayolu Taşıma Kanunu", (1, 4925, 5), "4925 sayılı"),
    ("4857 sayılı İş Kanunu", (1, 4857, 5), "4857 sayılı"),
    ("Karayolları Trafik Yönetmeliği", (7, 8182, 5), "Karayolları Trafik Yönetmeliği"),
    ("Karayolu Taşıma Yönetmeliği", (7, 24299, 5), "Karayolu Taşıma Yönetmeliği"),
]
ANAHTAR = ["karayolu", "karayolları", "trafik", "taşıma", "sürücü", "kurye",
           "tehlikeli mad", "ehliyet", "iş kanunu", "yetki belgesi",
           "mesleki yeterlilik", "takograf", "nakliyat", "çalışma süre", "kargo",
           "ulaştırma hizmetleri"]
HARF = "A-ZÇĞİÖŞÜ"
MADDE = re.compile(rf"((?:ek |geçici )?madde)\s+(\d+(?:/[{HARF}])?)\s*[-–—]", re.I)


def cek(url):
    for deneme in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                return r.read().decode("utf-8", "replace")
        except Exception:
            if deneme == 2:
                raise
            time.sleep(5)


def kucuk(t):
    return t.replace("İ", "i").replace("I", "ı").lower()


def temiz(h):
    h = re.sub(r"(?is)<(script|style).*?</\1>", " ", h)
    return " ".join(html.unescape(re.sub(r"(?s)<[^>]+>", " ", h)).split())


def maddeler(metin):
    """{'5': iz, 'Ek 1': iz, 'Geçici 3': iz, 'baş': iz}"""
    parca, ad, bas = {}, "baş", 0
    for m in [*MADDE.finditer(metin), None]:
        parca[ad] = parca.get(ad, "") + metin[bas:m.start() if m else len(metin)]
        if m:
            tur = kucuk(m.group(1))
            ad = ("Ek " if tur.startswith("ek") else "Geçici " if tur.startswith("ge") else "") + m.group(2)
            bas = m.start()
    return {k: hashlib.sha256(v.encode()).hexdigest()[:16] for k, v in parca.items()}


# Bankada kaynağı yazılı kayıt türleri: rapordaki adı
TURLER = {"questions": "soru", "imageQuestions": "levha sorusu", "coach": "koç kaydı", "facts": "kısa bilgi"}


def banka():
    return json.loads(cek(YAYIN))


def etkilenen(sorular, ifade, degisen):
    """Değişen maddelere dayanan, geri çekilmemiş kayıtların kimlikleri."""
    ids = []
    for q in sorular:
        kaynak = str(q.get("source", ""))
        if q.get("retiredAt") or ifade not in kaynak:
            continue
        nolar = re.findall(rf"(?:md\.|\bve|,)\s*(\d+(?:/[{HARF}]\b)?)", kaynak.split(ifade, 1)[1])
        if set(nolar) & set(degisen):
            ids.append(q["id"])
    return ids


def main():
    durum = json.load(open(DURUM, encoding="utf-8")) if os.path.exists(DURUM) else {}
    bulgu, hata = [], []
    simdi = datetime.now(timezone(timedelta(hours=3)))

    for ad, (tur, no, tertip), ifade in MEVZUAT:
        soru = f"MevzuatTur={tur}&MevzuatNo={no}&MevzuatTertip={tertip}"
        try:
            metin = temiz(cek(f"https://www.mevzuat.gov.tr/anasayfa/MevzuatFihristDetayIframe?{soru}"))
            # Yanlış numara yanlış metni izletmesin: ad, metnin başında geçmeli.
            if kucuk(ad.split("sayılı ")[-1]) not in kucuk(metin[:600]):
                raise ValueError(f"beklenen metin değil: {metin[:80]}")
            yeni = maddeler(metin)
            if len(yeni) < 20:
                raise ValueError(f"yalnız {len(yeni)} madde ayrıştırıldı")
        except Exception as e:
            hata.append(f"{ad}: okunamadı ({e})")
            continue
        eski = durum.get(f"m:{no}")
        durum[f"m:{no}"] = yeni
        print(f"{ad}: {len(metin)} karakter, {len(yeni)} parça")
        if isinstance(eski, dict) and eski != yeni:
            degisen = [k for k in {**eski, **yeni} if eski.get(k) != yeni.get(k)]
            b = banka()
            etki = {a: etkilenen(b.get(k, []), ifade, degisen) for k, a in TURLER.items()}
            ozet = "; ".join(f"{len(i)} {a}: {', '.join(i)}" for a, i in etki.items() if i)
            bulgu.append(f"**{ad}** değişti. Madde: {', '.join(degisen)}. "
                         f"Bu maddelere dayanan kayıtlar: {ozet or 'yok'}. "
                         f"[Metni aç](https://www.mevzuat.gov.tr/mevzuat?{soru})")

    try:
        ham = cek("https://www.resmigazete.gov.tr/")
        m = re.search(r"eskiler/\d{4}/\d{2}/(\d{8})", ham)
        gun = m.group(1) if m else f"{simdi:%Y%m%d}"
        metin = temiz(ham)
        bas = min((i for i in map(metin.find, ("YASAMA BÖLÜMÜ", "YÜRÜTME VE İDARE BÖLÜMÜ", "YARGI BÖLÜMÜ")) if i >= 0), default=-1)
        son = metin.find("İLÂN BÖLÜMÜ", bas)
        if bas < 0 or son < 0:
            raise ValueError("içindekiler bölümü bulunamadı")
        basliklar = [b.strip() for b in metin[bas:son].split("––")[1:]]
        print(f"Resmî Gazete {gun}: {len(basliklar)} başlık")
        ilgili = [b for b in basliklar if any(k in kucuk(b) for k in ANAHTAR)]
        if ilgili and f"g:{gun}" not in durum:
            bulgu.append(f"**Resmî Gazete {gun[6:]}.{gun[4:6]}.{gun[:4]}**, ilgili olabilecek başlıklar: "
                         + " | ".join(ilgili) + " ([aç](https://www.resmigazete.gov.tr/))")
        durum[f"g:{gun}"] = 1
    except Exception as e:
        hata.append(f"Resmî Gazete: okunamadı ({e})")

    sinir = f"g:{simdi - timedelta(days=10):%Y%m%d}"
    durum = {k: v for k, v in durum.items() if not (k.startswith("g:") and k < sinir)}
    os.makedirs(os.path.dirname(DURUM), exist_ok=True)
    json.dump(durum, open(DURUM, "w", encoding="utf-8"), indent=1, ensure_ascii=False)

    if bulgu or hata:
        satir = [f"# Kaynak izleme raporu ({simdi:%d.%m.%Y})", ""]
        for baslik, liste in (("Bulgular", bulgu), ("Okunamayan kaynaklar", hata)):
            if liste:
                satir += [f"## {baslik}", "", *(f"- {x}" for x in liste), ""]
        satir.append("Banka kendiliğinden değişmez; karar editöründür.")
        open(RAPOR, "w", encoding="utf-8").write("\n".join(satir))
    print("bulgu:", len(bulgu), "hata:", len(hata))


if __name__ == "__main__":
    main()
