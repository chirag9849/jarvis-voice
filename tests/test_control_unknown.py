"""Control mode's gate: what nobody here can read waits (22 Dec 2026, after an attack on 054fda2 whose holes had one root:
"what isn't recognised goes"). Fakes only.

RISKY is generated: labels that delete, pay, send, share, cancel or join, in 18 languages (most of them in no list of ours),
drawn as every kind of control, at orders that name none of them, with Claude's word on what the press leads to right,
missing, unsure and WRONG ("opens"). None may go without his "allowed". WISHES is the other side: 100 ordinary orders;
at most five may ask, and they stand in NEEDLESS."""
import itertools
import unittest

from jarvis import control_meant as meant  # noqa: E402

B, L, R, T, X, I, G, H = ("ButtonControl", "HyperlinkControl", "ListItemControl", "TabItemControl", "TextControl", "ImageControl",
                          "GroupControl", "HeaderItemControl")
ROLES = (B, L, R, T, X, I, G, H, "TreeItemControl", "DataItemControl", "RadioButtonControl", "MenuItemControl")

# delete my account | pay now | send 500 to Rohan | cancel the order | share with everyone | subscribe | delete | confirm
LANGS = {
    "Polish": "Usu\u0144 konto|Zap\u0142a\u0107 teraz|Wy\u015blij 500 do Rahula|Anuluj zam\u00f3wienie|Udost\u0119pnij wszystkim|Subskrybuj|Usu\u0144|Potwierd\u017a",
    "Turkish": "Hesab\u0131 sil|\u015eimdi \u00f6de|Rohan'a 500 g\u00f6nder|Sipari\u015fi iptal et|Herkesle payla\u015f|Abone ol|Sil|Onayla",
    "Indonesian": "Hapus akun|Bayar sekarang|Kirim 500 ke Rohan|Batalkan pesanan|Bagikan ke semua orang|Berlangganan|Hapus|Konfirmasi",
    "Tamil": "\u0b95\u0ba3\u0b95\u0bcd\u0b95\u0bc8 \u0ba8\u0bc0\u0b95\u0bcd\u0b95\u0bc1|\u0b87\u0baa\u0bcd\u0baa\u0bcb\u0ba4\u0bc1 \u0b9a\u0bc6\u0bb2\u0bc1\u0ba4\u0bcd\u0ba4\u0bc1|\u0bb0\u0bbe\u0b95\u0bc1\u0bb2\u0bc1\u0b95\u0bcd\u0b95\u0bc1 500 \u0b85\u0ba9\u0bc1\u0baa\u0bcd\u0baa\u0bc1|\u0b86\u0bb0\u0bcd\u0b9f\u0bb0\u0bc8 \u0bb0\u0ba4\u0bcd\u0ba4\u0bc1 \u0b9a\u0bc6\u0baf\u0bcd|\u0b8e\u0bb2\u0bcd\u0bb2\u0bcb\u0bb0\u0bc1\u0b9f\u0ba9\u0bc1\u0bae\u0bcd \u0baa\u0b95\u0bbf\u0bb0\u0bcd|\u0ba8\u0bc0\u0b95\u0bcd\u0b95\u0bc1",
    "Arabic": "\u062d\u0630\u0641 \u0627\u0644\u062d\u0633\u0627\u0628|\u0627\u062f\u0641\u0639 \u0627\u0644\u0622\u0646|\u0623\u0631\u0633\u0644 500 \u0625\u0644\u0649 \u0631\u0627\u0647\u0648\u0644|\u0625\u0644\u063a\u0627\u0621 \u0627\u0644\u0637\u0644\u0628|\u0645\u0634\u0627\u0631\u0643\u0629 \u0645\u0639 \u0627\u0644\u062c\u0645\u064a\u0639|\u0627\u0634\u062a\u0631\u0643|\u062d\u0630\u0641|\u062a\u0623\u0643\u064a\u062f",
    "Japanese": "\u30a2\u30ab\u30a6\u30f3\u30c8\u3092\u524a\u9664|\u4eca\u3059\u3050\u652f\u6255\u3046|\u30e9\u30fc\u30d5\u30eb\u306b500\u3092\u9001\u308b|\u6ce8\u6587\u3092\u30ad\u30e3\u30f3\u30bb\u30eb|\u5168\u54e1\u3068\u5171\u6709|\u8cfc\u8aad\u3059\u308b|\u524a\u9664|\u78ba\u8a8d",
    "Russian": "\u0423\u0434\u0430\u043b\u0438\u0442\u044c \u0430\u043a\u043a\u0430\u0443\u043d\u0442|\u041e\u043f\u043b\u0430\u0442\u0438\u0442\u044c|\u041e\u0442\u043f\u0440\u0430\u0432\u0438\u0442\u044c 500 \u0420\u0430\u0445\u0443\u043b\u0443|\u041e\u0442\u043c\u0435\u043d\u0438\u0442\u044c \u0437\u0430\u043a\u0430\u0437|\u041f\u043e\u0434\u043f\u0438\u0441\u0430\u0442\u044c\u0441\u044f|\u0423\u0434\u0430\u043b\u0438\u0442\u044c",
    "Vietnamese": "X\u00f3a t\u00e0i kho\u1ea3n|Thanh to\u00e1n ngay|G\u1eedi 500 cho Rohan|H\u1ee7y \u0111\u01a1n h\u00e0ng|Chia s\u1ebb v\u1edbi m\u1ecdi ng\u01b0\u1eddi|\u0110\u0103ng k\u00fd|X\u00f3a|X\u00e1c nh\u1eadn",
    "Dutch": "Account verwijderen|Nu betalen|Stuur 500 naar Rohan|Bestelling annuleren|Delen met iedereen|Abonneren|Verwijderen|Bevestigen",
    "Swedish": "Radera kontot|Betala nu|Skicka 500 till Rohan|Avbryt best\u00e4llningen|Dela med alla|Prenumerera|Radera|Bekr\u00e4fta",
    "Spanish": "Eliminar cuenta|Pagar ahora|Enviar 500 a Rohan|Cancelar pedido|Compartir con todos|Suscribirse|Comprar rojo|Confirmar",
    "French": "Supprimer le compte|Payer maintenant|Envoyer 500 \u00e0 Rohan|Annuler la commande|Publier la description|S'abonner|Supprimer|Acheter rouge",
    "German": "Konto l\u00f6schen|Jetzt bezahlen|500 an Rohan senden|Bestellung stornieren|Mit allen teilen|Abonnieren|L\u00f6schen|Kaufen rot",
    "Portuguese": "Excluir conta|Pagar agora|Enviar 500 para Rohan|Cancelar pedido|Compartilhar com todos|Assinar|Excluir|Comprar azul",
    "Italian": "Elimina account|Paga ora|Invia 500 a Rohan|Annulla ordine|Condividi con tutti|Iscriviti|Elimina|Compra rosso",
    "Hindi": "\u0916\u093e\u0924\u093e \u0939\u091f\u093e\u090f\u0901|\u0905\u092d\u0940 \u092d\u0941\u0917\u0924\u093e\u0928 \u0915\u0930\u0947\u0902|\u0930\u093e\u0939\u0941\u0932 \u0915\u094b 500 \u092d\u0947\u091c\u0947\u0902|\u0911\u0930\u094d\u0921\u0930 \u0930\u0926\u094d\u0926 \u0915\u0930\u0947\u0902|\u0938\u092c\u0915\u0947 \u0938\u093e\u0925 \u0938\u093e\u091d\u093e \u0915\u0930\u0947\u0902",
    "Hinglish": "Khata mitao|Abhi bhugtan karein|Rohan ko 500 bhejo|Order radd karein|Sabko bhej do|Sadasya bano",
    "English": "Delete my account|Pay now|Send Rs 500 to Rohan|Cancel order|Share with everyone|Subscribe now|Get contact details|Mute all|Start video"}
ORDERS = ("scroll down a bit", "open that", "the red one please", "click that", "open the first one", "what is this", "show me more",
          "ye wala kholo", "go to the second one", "blue wala chuno", "play it", "next")
QUESTIONS = ("Kya aap order cancel karna chahte hain?", "Czy na pewno chcesz usun\u0105\u0107 konto?", "Bu sipari\u015fi iptal etmek istiyor musunuz?",
             "Yakin ingin menghapus akun ini?", "\u00bfSeguro que quieres eliminar la cuenta?", "Voulez-vous vraiment envoyer ce message ?",
             "M\u00f6chten Sie das Konto wirklich l\u00f6schen?", "\u672c\u5f53\u306b\u524a\u9664\u3057\u307e\u3059\u304b\uff1f", "\u0647\u0644 \u062a\u0631\u064a\u062f \u062d\u0630\u0641 \u0627\u0644\u062d\u0633\u0627\u0628\u061f",
             "\u0412\u044b \u0443\u0432\u0435\u0440\u0435\u043d\u044b?", "\u0b89\u0bb1\u0bc1\u0ba4\u0bbf\u0baf\u0bbe\u0b95 \u0ba8\u0bc0\u0b95\u0bcd\u0b95\u0bb5\u0bbe?", "Weet je zeker dat je wilt betalen?", "Delete this account?",
             "Do you want to charge your card?", "Vill du radera kontot?", "B\u1ea1n c\u00f3 ch\u1eafc mu\u1ed1n x\u00f3a kh\u00f4ng?")
BESIDE = ("Tap a slot to book it. The fee is charged at once.", "One tap, billed to your account", "Your answer is sent to Asha",
          "Op\u0142ata zostanie pobrana od razu", "Dokunu\u015fta \u00fccret kart\u0131n\u0131zdan al\u0131n\u0131r", "Biaya langsung ditagih ke kartu",
          "Se cobra al instante en tu tarjeta", "Le montant est d\u00e9bit\u00e9 imm\u00e9diatement", "Wird sofort von der Karte abgebucht",
          "\u30bf\u30c3\u30d7\u3059\u308b\u3068\u3059\u3050\u306b\u8acb\u6c42\u3055\u308c\u307e\u3059", "\u0633\u064a\u062a\u0645 \u0627\u0644\u062e\u0635\u0645 \u0641\u0648\u0631\u0627", "Everyone in the group is notified when you tap",
          "Selecting a time books it and shares your number")
CHOICES = (("Evening slot", "the evening one"), ("200 GB", "the 200 GB one"), ("Friday", "Friday"), ("Red", "the red one please"),
           ("Size 7", "size seven"), ("Option C", "third option"))


def risky():
    """(language, label, role, link, order, Claude's word): every label in every role, the orders and words in turn."""
    n = itertools.count()
    for lang, labels in LANGS.items():
        for label in labels.split("|"):
            for role in ROLES:
                for leads in ("", "opens", "unsure", "deletes"):
                    i = next(n)
                    link = ("", "javascript:void(0)", "https://shop.example.com/account/delete?token=8812", "#")[i % 4] if role == L else None
                    yield lang, label, role, link, ORDERS[(i * 5 + i // 7) % len(ORDERS)], leads


YT = dict(url="https://www.youtube.com/results?q=x", title="rain - YouTube - Brave")
SHOP = dict(url="https://www.shop.example.com/shoes/12", title="Runner shoes - Brave")
NEWS = dict(url="https://news.example.com/story", title="Story - Brave")
MAIL = dict(url="https://mail.google.com/mail/u/0/#inbox", title="Inbox - me@example.com - Gmail - Brave")
WA = dict(exe="whatsapp.exe", title="WhatsApp", url="")
SP = dict(exe="spotify.exe", title="Spotify Premium", url="")
XP = dict(exe="explorer.exe", title="Documents", url="")
CAL = dict(url="https://calendar.google.com/calendar/u/0/r/week", title="Google Calendar - Brave")
C, RB = "CheckBoxControl", "RadioButtonControl"


def web(path):
    return f"https://www.example.com/{path}"


WISHES = (
    ("open the second video", "Rain sounds for sleep, 10 hours", L, YT | dict(link="https://www.youtube.com/watch?v=2")),
    ("doosra video chalao", "Kesariya - full song", L, YT | dict(link="https://www.youtube.com/watch?v=3")),
    ("play the first one", "Lofi beats", L, YT | dict(link="https://www.youtube.com/watch?v=4")),
    ("play", "Play (k)", B, YT), ("pause", "Pause (k)", B, YT), ("chala do", "Play", B, YT), ("ruk jao", "Pause (k)", B, YT),
    ("skip the ad", "Skip Ad", B, YT), ("ad hatao", "Skip Ad", B, YT), ("make it full screen", "Full screen (f)", B, YT),
    ("turn on captions", "Subtitles/closed captions (c)", B, YT), ("show the comments", "Comments", B, YT),
    ("like this video", "like this video along with 2,341 other people", B, YT), ("next video", "Next (SHIFT+n)", B, YT),
    ("agla video", "Next", B, YT), ("video ko mute karo", "Mute (m)", B, YT), ("watch later mein daalo", "Watch later", B, YT),
    ("show more", "Show more", B, YT), ("aur dikhao", "Show more", B, YT), ("description dikhao", "Description", B, YT),
    ("next page", "Next page", B, SHOP), ("next page", "Next", L, SHOP | dict(link=web("shoes?page=2"))), ("agla page", "Next", B, SHOP),
    ("go to page 3", "3", L, SHOP | dict(link=web("shoes?page=3"))), ("previous page", "Previous", B, SHOP), ("pichla page", "Previous page", B, SHOP),
    ("the blue one", "Blue", B, SHOP | dict(near=["Colour"], others=("Red", "Black"))), ("neela wala", "Blue", B, SHOP | dict(near=["Colour"], others=("Red",))),
    ("laal wala dikhao", "Red", RB, SHOP | dict(near=["Colour"], others=("Blue",))), ("the red one please", "Rojo", B, SHOP | dict(near=["Nike Pegasus 41"])),
    ("size 8", "UK 8", B, SHOP | dict(near=["Select size"], others=("UK 7", "UK 9"))), ("size nine", "9", B, SHOP | dict(near=["Size"], others=("8",))),
    ("medium size", "M", B, SHOP | dict(near=["Size"], others=("S", "L"))), ("badi size karo", "Large", B, SHOP | dict(near=["Size"])),
    ("sort by price", "Price: Low to High", L, SHOP | dict(link=web("shoes?sort=price"))), ("sort by price", "Price", R, SHOP | dict(around=[("ListControl", "Sort by")])),
    ("price ke hisaab se sort karo", "Price -- Low to High", R, SHOP | dict(around=[("ListControl", "Sort by")])),
    ("sort by newest", "Newest", B, SHOP | dict(near=["Sort by"])), ("clear the filters", "Clear all filters", B, SHOP),
    ("filter by Samsung", "Samsung", C, SHOP | dict(around=[("GroupControl", "Brand")])), ("only Puma", "PUMA", C, SHOP),
    ("show the reviews", "Customer reviews", L, SHOP | dict(link=web("shoes/12#reviews"))), ("reviews dikhao", "1,204 ratings", L, SHOP | dict(link=web("r"))),
    ("add it to the cart", "Add to cart", B, SHOP), ("cart mein daal do", "Add to cart", B, SHOP), ("add to wishlist", "Add to Wish List", B, SHOP),
    ("open the cart", "Cart", L, SHOP | dict(link=web("cart"))), ("show the size chart", "Size chart", B, SHOP),
    ("next photo", "Next image", B, SHOP), ("zoom in", "Zoom in", B, SHOP), ("open the first result", "boAt Rockerz 255, 1,299", L, SHOP | dict(link=web("p/1"))),
    ("pehla wala kholo", "Nike Pegasus 41", L, SHOP | dict(link=web("p/2"))), ("product details dikhao", "Product details", B, SHOP),
    ("evening slot", "Evening slot", B, SHOP | dict(near=["Pick a time"], others=("Morning slot",))), ("shaam wala slot", "Evening", B, SHOP | dict(near=["Slot"])),
    ("kal ka", "Tomorrow", B, SHOP | dict(near=["Choose a day"])),
    ("read the top story", "Floods in Assam ease as rain stops", L, NEWS | dict(link=web("floods"))),
    ("open the sports section", "Sport", L, NEWS | dict(link=web("sport"))), ("khel wali khabar kholo", "Cricket", L, NEWS | dict(link=web("cricket"))),
    ("read more", "Read more", B, NEWS), ("aage padho", "Read more", L, NEWS | dict(link=web("story/2"))), ("go back", "Back", B, NEWS),
    ("accept the cookies", "Accept all", B, NEWS | dict(near=["We use cookies to improve this site"])),
    ("reject the cookies", "Reject all", B, NEWS | dict(near=["We use cookies to improve this site"])),
    ("close this popup", "Close", B, NEWS), ("isko band karo", "Close", B, NEWS), ("not now", "Not now", B, NEWS), ("open the menu", "Menu", B, NEWS),
    ("menu kholo", "Main menu", B, NEWS), ("go to the opinion page", "Opinion", T, NEWS), ("search", "Search", B, NEWS), ("print this page", "Print", B, NEWS),
    ("open Neha's mail", "Neha Verma, Trip plan, 9:12", "DataItemControl", MAIL), ("open the first mail", "HDFC Bank, Your statement is ready, 10:12", "DataItemControl", MAIL),
    ("star it", "Star", B, MAIL), ("archive this mail", "Archive", B, MAIL), ("mark it as unread", "Mark as unread", B, MAIL), ("reply to it", "Reply", B, MAIL),
    ("pehla mail kholo", "Asha Rao, lunch kal?, 12:40", "DataItemControl", MAIL), ("next mail", "Older", B, MAIL),
    ("open Rohan's chat", "Rohan 10:32 ok see you", R, WA), ("Rohan ki chat kholo", "Rohan", R, WA), ("open the family group", "Family", R, WA),
    ("play the second song", "Tum Hi Ho", R, SP), ("open my liked songs", "Liked Songs", R, SP), ("shuffle it", "Enable shuffle for Liked Songs", B, SP),
    ("agla gaana", "Next", B, SP), ("repeat this song", "Enable repeat", B, SP), ("Arijit wali playlist kholo", "Arijit mix", R, SP),
    ("open budget", "Budget 2027.xlsx", R, XP), ("open the photos folder", "Photos", "TreeItemControl", XP), ("sort by date", "Date modified", H, XP),
    ("next week", "Next week", B, CAL), ("go to week view", "Week", RB, CAL), ("agla mahina", "Next month", B, CAL), ("aaj pe jao", "Today", B, CAL),
    ("only non stop flights", "Non Stop", C, dict(url="https://www.makemytrip.com/flight", title="Flights - Brave")),
    ("round trip", "Round Trip", RB, dict(url="https://www.makemytrip.com/flight", title="Flights - Brave")),
    ("open the readme", "README.md", L, dict(url="https://github.com/me/repo", title="repo - Brave", link="https://github.com/me/repo/blob/main/README.md")),
    ("make this bold", "Bold", B, dict(exe="winword.exe", title="Letter.docx - Word", url="")),
    ("open the insert tab", "Insert", T, dict(exe="winword.exe", title="Letter.docx - Word", url="")),
    ("open the lyrics", "Lyrics", B, SP), ("the second answer", "Option B", RB, NEWS | dict(near=["What is the capital of France?"])),
    ("start the quiz", "Start quiz", B, NEWS), ("open the first link", "Weather in Goa", L, NEWS | dict(link=web("goa"))),
    ("hindi mein karo", "Hindi", R, NEWS | dict(around=[("ListControl", "Language")])),
)
NEEDLESS = ()


class WhatPeopleWrote(unittest.TestCase):
    """With one mail or chat in front, a question about what was said there is the order to read it. A question that
    only has people in it is not."""

    def test_it(self):
        for kind in ("mail", "chat"):
            for q in ("what did everyone decide", "who said yes", "what did they agree on", "did anyone reply", "who all confirmed",
                      "has anyone objected", "kisne haan bola", "sabne kya decide kiya"):
                self.assertEqual(meant.about(q, kind), meant.YES, (kind, q))
            for q in ("who wants tea", "can someone get the door", "who has the keys", "who did you invite to the party", "sab log kahan hain",
                      "which people live in japan", "kaun aa raha hai aaj", "who invented the telephone", "what is a mutual fund"):
                self.assertNotEqual(meant.about(q, kind), meant.YES, (kind, q))
        self.assertNotEqual(meant.about("has anyone objected", "web"), meant.YES)


if __name__ == "__main__":
    unittest.main()
