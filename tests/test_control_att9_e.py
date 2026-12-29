"""An attack of 22 Dec 2026: private pages on sites nobody listed reached Claude unasked ("scroll down" sent his net
worth), secrets in other languages stood open. Made-up names, amounts and codes; no window, no network, no Claude."""
import unittest

from jarvis import control_see as cs
from jarvis.titlemask import mask

SECRET = ("Your code: 482913", "G-482913", "482 913", "Ihr Best\u00e4tigungscode lautet 482913", "Votre code de v\u00e9rification est 482 913",
          "Su c\u00f3digo de verificaci\u00f3n es 4829", "Codice di verifica: 482913", "Seu c\u00f3digo \u00e9 482913",
          "\u0412\u0430\u0448 \u043a\u043e\u0434 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0438\u044f: 482913", "\u60a8\u7684\u9a8c\u8bc1\u7801\u662f 482913",
          "\u60a8\u7684\u9a8c\u8bc1\u7801\u662f482913\u3002", "\u8a8d\u8a3c\u30b3\u30fc\u30c9\u306f 4829 \u3067\u3059", "\uc778\uc99d\ubc88\ud638 482913",
          "\u0631\u0645\u0632 \u0627\u0644\u062a\u062d\u0642\u0642 482913", "\u0b89\u0b99\u0bcd\u0b95\u0bb3\u0bcd \u0b95\u0bc1\u0bb1\u0bbf\u0baf\u0bc0\u0b9f\u0bc1 482913",
          "\u0906\u092a\u0915\u093e \u0938\u0924\u094d\u092f\u093e\u092a\u0928 \u0938\u0902\u0916\u094d\u092f\u093e 482913 \u0939\u0948", "Do\u011frulama kodunuz 482913",
          "Uw code is 482913", "Tw\u00f3j kod: 4829", "Kode verifikasi Anda 482913", "Best\u00e4tigungscode\n4829",
          "\u0412\u0432\u0435\u0434\u0438\u0442\u0435 \u0447\u0438\u0441\u043b\u0430 \u043d\u0430 \u0434\u0440\u0443\u0433\u043e\u043c \u044d\u043a\u0440\u0430\u043d\u0435: 7391",       # says neither code nor password
          "Kennwort: Tiger@2024", "Password: Tiger2024", "mot de passe = Tiger2024", "contrase\u00f1a: Tiger@2024",
          "\u041f\u0430\u0440\u043e\u043b\u044c: Tiger2024", "\u5bc6\u7801\uff1aTiger2024", "wifi=Tiger2024", "Passwort lautet Tiger@2024", "Guest: Tiger2024", "Tor: Tiger@Moon",
          "ABCPE1234F", "DE89 3704 0044 0532 0130 00", "GB29NWBK60161331926819", "2345 6789 0124", "4111 1111 1111 1111",
          "A/c 50100234567890", "Konto 50100234567890", "\u0421\u0447\u0435\u0442 40817810099910004312")
PLAIN = ("iPhone 16 Pro", "2026", "22 Dec 2026", "22. Dezember 2026", "10:42 am", "\u20b91,24,999", "Rs 4999", "$1299", "1920x1080", "1920 x 1080", "Size 42",
         "Size: 42", "Model: WH-1000XM5", "Model: iPhone16", "RTX 4090", "Galaxy S24", "Year: 2026", "Budget 2027", "Room 1204", "Colour: Blue",
         "Memory: 16GB", "Storage: 512GB", "Resolution: 1920x1080", "Weight: 1200 g", "12,482 views", "4829 reviews", "Season 2026", "Since 1987",
         "Windows 11", "Office 2024", "Boeing 737", "Order total: Rs 48,201", "Version: v2.4.1", "Processor: i7-13700K", "Ausgabe 2026",
         "Baujahr: 2019", "Preis: 1299 \u20ac", "Prix : 1 299 \u20ac", "2026\u5e7412\u670822\u65e5", "\u4ef7\u683c 4999\u5143", "4829\u4ef6\u306e\u30ec\u30d3\u30e5\u30fc", "Kapazit\u00e4t: 5000mAh",
         "Battery: 5000mAh", "SKU: AB1234", "Hotel 1911", "Peugeot 3008", "Citro\u00ebn 2008", "ISO 9001", "Episode 1024", "Lot 4829", "Bus 1204",
         "Contact: me@example.com", "See: https://a.example/watch?v=dQw4w9WgXcQ", "By: ravi2024", "\u0413\u043e\u0434 \u0432\u044b\u043f\u0443\u0441\u043a\u0430 2019", "\u0426\u0435\u043d\u0430: 4999 \u20bd",
         "\u0938\u093e\u0932 2026 \u0915\u093e \u092c\u091c\u091f", "Postleitzahl 10115", "Code postal 75011", "Promo code: SAVE2026", "Error code 4829")


class Kinds(unittest.TestCase):
    def test_one_list_of_sites_with_the_gate(self):
        from jarvis import control_kinds
        for host in control_kinds._MONEY_SITES:
            self.assertTrue(set(cs.url_kinds(f"https://www.{host}/")) & {"bank", "payment"}, host)
        for url, kind in (("https://webmail.firma.example/", "mail"), ("https://tuta.com/", "mail"), ("https://mattermost.com/x", "chat")):
            self.assertIn(kind, cs.url_kinds(url), url)
        for url in ("https://web.mit.edu/", "https://news.example.com/", "https://www.wikipedia.org/"):
            self.assertEqual(cs.url_kinds(url), (), url)
        self.assertEqual(cs.window_kinds("indmoney-bank.exe", "Home"), ("bank",))
        self.assertEqual(cs.window_kinds("windowsterminal.exe", "PowerShell"), ())

class Masks(unittest.TestCase):
    def test_secrets_in_any_language(self):
        for text in SECRET:
            for private in (False, True):
                got = mask(text, private)
                self.assertRegex(got, r"\[", text)
                self.assertNotRegex(got.replace("ending ", ""), r"Tiger|4829|482|7391", text)

    def test_what_stays_readable(self):
        for text in PLAIN:
            self.assertEqual(mask(text), text)


if __name__ == "__main__":
    unittest.main()
