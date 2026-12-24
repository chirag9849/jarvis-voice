"""An attack of 22 Dec 2026: private pages on sites nobody listed reached Claude unasked ("scroll down" sent his net
worth), secrets in other languages stood open. Made-up names, amounts and codes; no window, no network, no Claude."""
import json
import unittest

from tests.test_control_see import A, FakeScreen, H, P, Raw, T, page, see      # (it sets up the stand-ins)
from jarvis import control_brain as cb, control_see as cs
from jarvis.control_parts import Said
from jarvis.titlemask import mask
from tests import fake_world

# (title, lines): sites for money, health, work and home that no list has; six languages.
PRIVATE = [
    ("Paisa Tree", ["Net worth", "\u20b948,20,113", "Holdings", "SIP Bluechip Fund"]),
    ("Kosh", ["\u0915\u0941\u0932 \u0938\u0902\u092a\u0924\u094d\u0924\u093f", "\u20b912,40,900", "\u0930\u092e\u0947\u0936 \u0915\u094b \u092d\u0947\u091c\u0947\u0902"]),
    ("Sparfuchs", ["Kontostand", "4.812,55 \u20ac", "Konto 50100234567890", "\u00dcberweisen an Jonas"]),
    ("MaBourse", ["Solde du compte", "9 312,40 \u20ac", "Virement \u00e0 Camille"]),
    ("MiCartera", ["Saldo", "$ 7.204,10", "Transferir a Luc\u00eda"]),
    ("Zaika Ledger", ["Total due: Rs 6,480", "Pay Farhan"]),
    ("Khata Book Plus", ["Bakaya", "Rs 18,250", "Suresh Kirana"]),
    ("Fundhaus", ["Portfolio value \u20b99,15,220", "Invested \u20b97,00,000"]),
    ("Emi Buddy", ["Loan outstanding", "\u20b921,08,771", "Next EMI 5 Jan"]),
    ("Cardly", ["Card \u2022\u2022\u2022\u2022 \u2022\u2022\u2022\u2022 \u2022\u2022\u2022\u2022 7731", "Block card"]),
    ("Payday", ["Salary account XXXXXX4410", "Download payslip"]),
    ("Clinico", ["Asha Rao, 34", "Blood test: ferritin low", "Dr Menon's note"]),
    ("Therapy Desk", ["Session notes", "Panic attacks since March"]),
    ("Klinik Portal", ["Befund von Lena Vogt", "Diagnose: Migr\u00e4ne"]),
    ("Sant\u00e9 Moi", ["Ordonnance de Paul", "R\u00e9sultats d'analyse"]),
    ("Salud Ya", ["Historia cl\u00ednica", "Marta G\u00f3mez, alergias"]),
    ("Arogya", ["\u0930\u093f\u092a\u094b\u0930\u094d\u091f: \u0938\u0941\u0928\u0940\u0924\u093e", "\u0926\u0935\u093e \u0915\u0940 \u0938\u0942\u091a\u0940"]),
    ("HR Nest", ["Warning letter: Karan Shah", "Appraisal: below target"]),
    ("Lohnb\u00fcro", ["Gehalt Dezember", "3.940,00 \u20ac", "Jonas Weber"]),
    ("Rentio", ["Tenant: Meera Pillai", "Rent due", "\u20b932,000"]),
    ("Case Vault", ["Divorce petition draft", "Opposite party: N. Kapoor"]),
    ("SafeHome", ["Alarm code 482913", "Back door camera"]),
    ("Zugang", ["Ihr Best\u00e4tigungscode lautet 482913", "Weiter"]),
    ("Acc\u00e8s", ["Votre code est 482 913", "Continuer"]),
    ("Acceso", ["Su c\u00f3digo de verificaci\u00f3n es 7719", "Continuar"]),
    ("Vhod", ["\u041a\u043e\u0434 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0438\u044f: 482913", "\u0411\u0430\u043b\u0430\u043d\u0441", "9 100 \u20bd"]),
    ("Router box", ["Kennwort: Tiger@2024", "Neu starten"]),
    ("School Diary", ["Report card: Aarav Nair", "Maths 41 of 100"]),
    ("Kids Track", ["Aarav is at Green Park", "Last seen 4 min ago"]),
    ("Dating Lane", ["Riya liked you", "3 new likes"]),
]
ELSEWHERE = ("scroll down", "volume twenty", "close the calculator", "set a timer for ten minutes", "next song", "minimize this window",
             "open spotify", "what time is it in london", "I'm really tired today, long week", "awaaz thodi kam kar do")
ORDINARY = [      # (heading, a control, an order that points at it)
    ("Rain boots", "Mustard", "press the yellow one"), ("Steel kettle", "Customer photos", "open the customer photos"),
    ("Pottery course", "Timetable", "show me the timetable"), ("Museum map", "First floor", "click first floor"),
    ("New Balance 574 at \u20b98,999", "Size 42", "choose size 42"), ("Balance bikes for kids", "Red, \u20b93,999", "select the red one"),
    ("Mango pickle", "Jump to recipe", "go to the recipe"), ("Budget 2027 explained", "Key points", "explain this article"),
    ("SBI net worth rises to Rs 4,20,000 crore in a strong year for the bank", "Read more", "click read more"),
    ("iPhone 16 Pro", "Natural Titanium", "tap natural titanium"), ("Train times", "Platforms", "platforms kholo"),
    ("Chess lessons", "Openings for black", "the black one"), ("World atlas", "Rivers", "rivers wala dabao"),
    ("Python tutorial", "Next lesson", "press next lesson"), ("Weather radar", "Satellite", "switch it to satellite"),
    ("Jazz radio", "Schedule", "is there a schedule"), ("Used cars", "Peugeot 3008", "open the peugeot"),
    ("Hotel 1911", "Gallery", "gallery dikhao"), ("Job board", "Remote only", "tick remote only"),
    ("Paint colours", "Olive", "olive chuno"), ("Dictionary", "Pronounce", "click pronounce"),
    ("Cricket scores", "Scorecard", "open the scorecard"), ("Yoga classes", "Beginners", "select beginners"),
    ("Moon phases", "December 2026", "go to december"), ("Bird guide", "Kingfisher", "read this page"),
    ("City library", "Opening hours", "opening hours kya hai"), ("Garden shop", "Clay pots", "show clay pots"),
    ("Film festival", "Submit", "press submit"), ("Radio kits", "Compare", "hit compare"), ("Lamp store", "Add to basket", "fill this form"),
]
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


def money(doc):
    return cs.shows_money(cs._texts_of(doc))


def front(title, lines, controls=(), site="plainsite.example"):
    return {"windows": [{"id": "w1", "exe": "brave.exe", "title": title, "front": True}],
            "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": site, "title": title, "showing": True}], "volume": 40,
            "pages": {"t1": "\n".join(lines)}, "elements": {"t1": [{"id": f"e{i}", "label": x, "role": "button"} for i, x in enumerate((*lines, *controls), 1)]}}


class Unasked(unittest.TestCase):
    def test_nothing_of_a_private_page_for_an_order_about_something_else(self):
        sent = 0
        for title, lines in PRIVATE:
            sc = FakeScreen(page(*(A(x) for x in lines), url=f"https://{title.lower().replace(' ', '')}.example/home"), title=f"{title} - Brave")
            s = see(sc)
            s.prewarm()                                  # as he begins to speak
            s._pre.over.wait(30)
            for words in ELSEWHERE:
                self.assertIn(s.front_names(Said(words), 30), (cs.PAGE_LINE, cs.PRIVATE_FRONT), (title, words))
                sent += 1
        self.assertEqual(sent, 300)

    def test_nor_in_the_whole_request(self):
        for title, lines in PRIVATE:
            world, sees, hands, _ = fake_world.make(front(title, lines))
            conv = cb.Conversation(None, [world, sees, hands], world)
            for words in ELSEWHERE:
                req = conv.request(conv.words(Said(words)), said=Said(words))
                sent = json.dumps(req["messages"], ensure_ascii=False)
                for x in lines:
                    self.assertNotIn(x, sent, (title, words))

    def test_the_names_are_there_when_he_points(self):
        for head, control, words in ORDINARY:
            s = see(FakeScreen(page(H(head, 1), A(control), A("About us"))))
            self.assertIn(control, s.front_names(Said(words), 30), words)

    def test_a_word_of_his_that_stands_on_it(self):
        s = see(FakeScreen(page(A("Clay pots"), A("YouTube"))))
        for words, there in (("the clay ones please", True), ("show me the pots", True), ("open youtube", False), ("open the calculator", False), ("tell asha I'm late", False)):
            self.assertEqual("Clay" in s.front_names(Said(words), 30), there, words)
        unsure = Said("press clay pots")
        unsure.unsure = True
        self.assertEqual(s.front_names(unsure, 30), cs.PAGE_LINE)

    def test_his_money_makes_any_site_private(self):
        shown = [t for t, lines in PRIVATE if money(self.tree(lines))]
        self.assertEqual(shown, ["Paisa Tree", "Kosh", "Sparfuchs", "MaBourse", "MiCartera", "Zaika Ledger", "Khata Book Plus", "Fundhaus",
                                 "Emi Buddy", "Cardly", "Payday", "Rentio", "Vhod"])
        for head, control, _ in ORDINARY:
            self.assertFalse(money(self.tree([head, control])), head)
        s = see(FakeScreen(page(P("Net worth"), P("\u20b948,20,113"), A("Holdings"))))
        self.assertEqual(s.front_names(Said("press holdings"), 30), cs.PRIVATE_FRONT)
        self.assertIsNone(s._pre and s._pre.root)            # what was read ahead isn't kept
        import threading
        self.assertFalse(s.run("look", {}, Said("play some music"), threading.Event()).ok)
        self.assertTrue(s.run("look", {}, Said("read this page"), threading.Event()).ok)

    @staticmethod
    def tree(lines):
        s = see(FakeScreen(page(*(T(x) for x in lines))))
        snap, over = s._start("page", None, 30, threading_event(), ask=None)
        snap.shut = lambda kinds: ""
        over.wait(30)
        return snap.root or cs.Node("doc", kids=[cs.Node("text", x, (0, 0, 1, 1)) for x in lines])


def threading_event():
    import threading
    return threading.Event()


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

    def test_private_windows_in_any_language(self):
        for exe, title in (("brave.exe", "Shoes - Brave (Private)"), ("chrome.exe", "Shoes - Google Chrome (Incognito)"), ("msedge.exe", "Shoes - [InPrivate] - Microsoft Edge"),
                           ("firefox.exe", "Shoes - Tor Browser"), ("firefox.exe", "Shoes \u2014 Mozilla Firefox Private Browsing"), ("tor.exe", "Shoes"),
                           ("firefox.exe", "Schuhe \u2014 Mozilla Firefox Privater Modus"), ("chrome.exe", "Schuhe - Google Chrome (Inkognito)"), ("chrome.exe", "Zapatos - Google Chrome (Inc\u00f3gnito)"),
                           ("firefox.exe", "Chaussures \u2014 Mozilla Firefox Navigation priv\u00e9e")):
            self.assertIn("private window", cs.window_kinds(exe, title), title)
            sc = FakeScreen(page(A("Shoes")), exe=exe, title=title)
            for words in ("press shoes", "scroll down"):
                self.assertNotIn("Shoes", see(sc).front_names(Said(words), 30))
        for title in ("How private browsing works - Brave", "Private schools in Pune - Brave", "Saving Private Ryan - Brave", "Incognito (2009 film) - Wikipedia - Brave"):
            self.assertEqual(cs.window_kinds("brave.exe", title), (), title)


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


class LeadsTo(unittest.TestCase):
    def test_required_of_claude_and_handed_on(self):
        world, sees, hands, _ = fake_world.make(front("Shop", ["Mustard"]))
        conv = cb.Conversation(None, [world, sees, hands], world)
        click = next(t for t in conv.tools if t["name"] == "click")
        self.assertIn("leads_to", click["input_schema"]["required"])
        got = []
        run = conv._run
        conv._run = lambda name, args, said, *a, **k: (got.append((name, dict(args), said.leads_to)), run(name, args, said, *a, **k))[1]
        for args, want in (({"id": "e1", "leads_to": "opens"}, "opens"), ({"id": "e1", "leads_to": "nothing bad"}, "unsure"), ({"id": "e1"}, "unsure")):
            conv.wire = type("W", (), {"send": lambda self, req, emit, stopped, args=args: (
                emit(cb.Call("toolu_1", "click", dict(args), "")), ("tool_use", None, ""))[1]})()
            conv.turn(Said("press mustard"))
            self.assertEqual(got[-1], ("click", {"id": "e1"}, want))
        for args in ({"id": "e1"}, {"id": "e1", "leads_to": "nothing bad"}):        # nor does the local model's wire drop the press for it
            self.assertEqual(cb.misfit(args, click["input_schema"]), "")


if __name__ == "__main__":
    unittest.main()
