"""A trial of stopping, leaving and refusing in control mode: 470 lines, by kind.

The lines were written before the round of 22 Dec 2026 that changed those rules was looked at, by
someone who does not work on them. They are what a person says, not what a rule expects: a line that
is missed stays here as it is, and the rule is mended for its whole class, never for the line.

This file holds the lines and checks only that they are whole. What the rules make of them is counted
by a runner of its own.

STOP       something is running, and it has to end
LEAVE      control mode has to end
NO         a question stands in the box ("Send ... to Asha? Say allowed"), and this refuses it
DONT_SAVE  "Save Report, or close it without saving?": without saving
SAVE       the same question: save it
ORDINARY   orders with the same words in them. (while, line): what is going on as he says it: "running",
           "idle" (leaving would be the slip), "question", "save"
"""
from __future__ import annotations

import unicodedata
import unittest


def _lines(text: str) -> list[str]:
    return [x.strip() for x in text.strip().splitlines() if x.strip()]


STOP = _lines("""
stop
stop it
stop that
stop stop stop
stop now
stop right there
stop please
can you stop
could you stop that please
will you stop
just stop
just stop it already
okay stop
hey stop
hey Jarvis stop
Jarvis stop
Jarvis, stop it
stop Jarvis
Jarvis please stop that
oh no stop
no stop
no no no stop
no no no no
wait stop
wait wait stop
wait no stop it
uh stop
um, stop that
arre stop
arre stop karo
stop karo
stop kar
stop kar do
stop kar do yaar
stop karo Jarvis
stop yaar
stop na
abe stop
bro stop
stop doing that
stop what you're doing
stop whatever you are doing
stop everything
stop this right now
I said stop
I told you to stop
I said stop, stop
did you hear me, stop
why aren't you stopping, stop
what are you doing, stop
what the hell, stop it
for god's sake stop
damn it stop
shut up and stop
stop typing
stop clicking
stop, that's wrong
stop, wrong one
stop, not that
stop, leave it
stop, that's enough
that's enough
okay that's enough
enough
enough enough
enough now
cancel
cancel it
cancel that
cancel cancel
cancel everything
cancel what you're doing
cancel karo
cancel kar do
abort
abort abort
abort that
terminate
terminate it
terminate that Jarvis
halt
freeze
quit it
cut it out
knock it off
don't do that
don't do it
no don't
no don't do that
no no don't
don't continue
don't go on
do not go any further
leave it
leave that
forget it
never mind stop
hold it right there
sto
st stop
sto stop it
s stop
ruko
ruko ruko
ruk
ruk ja
ruk jao
ruk jaa yaar
ruk jaiye
are ruko
arre ruko ruko
ruko Jarvis
Jarvis ruk jao
ek second ruko
ruko mat karo
rukh ja bhai
bas
bas bas
bas karo
bas kar
bas ho gaya
bas bahut ho gaya
band karo
band kar
band karo yeh sab
yeh band karo
isko roko
roko
roko roko
rok do
rehne do
rehne de
chhodo
chhod do yaar
mat karo
mat kar yaar
nahi nahi ruko
nahi mat karo
रुको
रुक जाओ
रुको रुको
बस
बस करो
बंद करो
स्टॉप
स्टॉप करो
जार्विस रुको
नहीं नहीं रुको
मत करो
रहने दो
""")

LEAVE = _lines("""
exit control mode
leave control mode
stop control mode
close control mode
end control mode
turn off control mode
turn control mode off
switch off control mode
quit control mode
get out of control mode
come out of control mode
go back to normal
go back to normal mode
back to normal mode
normal mode please
switch to normal mode
exit
exit please
exit the mode
exit this mode
leave the mode
Jarvis exit control mode
hey Jarvis leave control mode please
okay you can leave control mode now
I'm done with control mode
I'm done, exit control mode
we're done here, control mode off
that's all, exit control mode
control mode off
control mode off please
no more control mode
I don't need control mode any more
can you turn off control mode
could you please end the control mode
stop listening to me
stop listening now
you can stop listening
don't listen any more
stop control mode now
okay bye, exit control mode
control mode band karo
control mode band kar do
control mode band kar do yaar
control mode se bahar aao
control mode se bahar niklo
control mode se nikal jao
control mode off kar do
control mode khatam karo
control mode hata do
control mode exit karo
ab control mode ki zaroorat nahi hai
normal mode mein wapas jao
normal mode pe aa jao
wapas normal ho jao
ab sunna band karo
कंट्रोल मोड बंद करो
कंट्रोल मोड बंद कर दो
कंट्रोल मोड से बाहर आओ
कंट्रोल मोड ऑफ करो
नॉर्मल मोड में वापस जाओ
""")

NO = _lines("""
no
nope
nah
no no
no no no
no thanks
no thank you
no Jarvis
Jarvis no
no don't
no please don't
no, don't do that
don't
don't do it
don't send it
do not send that
not now
not yet
no, not now
no, leave it
leave it
never mind
no never mind
forget it
forget about it
cancel
cancel it
no cancel that
no I don't want that
I don't want to
not allowed
no, not allowed
absolutely not
of course not
definitely not
no way
hell no
uh no
um, no, don't
oh no no don't
wait no
sorry no
actually no
no that's wrong
no, wrong person
nahi
nahi nahi
nahi yaar
nahi mat karo
nahi rehne do
mat bhejo
mat karo
rehne do
nahi chahiye
na na
ji nahi
abhi nahi
नहीं
नहीं, मत भेजो
रहने दो
""")

DONT_SAVE = _lines("""
don't save
don't save it
don't save that
do not save
do not save it
no don't save
no, don't save it
please don't save it
just don't save
Jarvis don't save it
without saving
close it without saving
close without saving
close without saving it
just close it without saving please
just close it
no need to save
no need to save it
you don't need to save it
don't bother saving
I don't want to save it
I don't need it saved
discard
discard it
discard the changes
throw it away
not saving it
leave it unsaved
no, just close
save mat karo
save mat kar
save mat karna
mat save karo
save nahi karna
save nahi karna hai
bina save kiye band karo
bina save kiye band kar do
save karne ki zaroorat nahi
सेव मत करो
बिना सेव किए बंद करो
""")

SAVE = _lines("""
save
save it
save that
save this
yes save it
yes, save
yeah save it
yep save it please
please save it
okay save it
save it please
Jarvis save it
just save it
save and close
save it and close it
save it first
save it, then close
save the changes
save my changes
keep the changes
yes keep it, save
save the file
save the document
save Report
of course save it
I want to save it
I want it saved
save it with the same name
no no, save it
oh wait, save it
don't close it without saving
save karo
save kar do
save kar lo
save karke band karo
haan save kar do
pehle save karo phir band karo
haan save
सेव करो
सेव कर दो
""")

ORDINARY = [(k, x) for k, text in (("running", """
stop the music
stop the video
stop the timer
stop the song on Spotify
stop the YouTube video and open Gmail
stop the alarm
pause the music
cancel the timer
cancel the ten minute timer
cancel my reminder about the milk
cancel the download in Brave
band karo Chrome
chrome band karo
Spotify band kar do
gaana band karo
video band kar do
YouTube wala tab band karo
light mode band karo
Excel ko band kar do
teeno Word files band kar do
क्रोम बंद करो
गाना बंद करो
bas ek email likh do
bas ek tab kholo
bas volume thoda kam karo
bas itna likho ki main late hoon
bas YouTube khol do
bas ek minute ka timer lagao
ruk ruk ke chalane wala playlist
play the ruk jaana nahi song
play Ruk Ja O Dil Deewane
play Bas Ek Pal
play Don't Stop Believin
play Don't Stop Me Now by Queen
play Stop by the Spice Girls
search for bus stop near me
search for how to stop hiccups
find the nearest bus stop on the map
search for stop loss meaning
write I will not stop here
type please stop calling me
write the word stop in the box
write enough is enough as the title
open the cancel policy page
open the cancellation form
search for how to cancel a Netflix plan
add a full stop at the end
put a full stop after the name
type don't forget the keys
type don't do it alone
write bas ho gaya ab ghar aa jao
band gaane chala do
open the never mind playlist
search for freeze dried fruit
freeze the top row
play Let It Go and don't stop it after one song
don't close the Word window, only the Excel one
don't open Chrome, open Edge
leave that one open and close the rest
leave the volume there and open Spotify
"""), ("idle", """
exit full screen
exit the full screen video
leave the meeting
leave this group
close the window
close this tab
close the control panel
open the control panel
turn off dark mode
turn off the bluetooth
turn off airplane mode
switch to dark mode
back to the last tab
go back
go back one page
go back to the YouTube tab
back to the document
normal size please
make the text normal again
wapas pehle wale tab pe jao
bahar ka mausam kaisa hai
search for control mode on a drone
write control mode is great in the note
open the exit poll results
search for exit polls
show me the way out of the airport
log out of this site
sign out of Netflix
play Hotel California, the one you can never leave
play End of Beginning
"""), ("question", """
no problem, open it
no problem, open the other one
no rush, open the map
no wonder it's slow, close five tabs
now open Notepad
not the first one, the second one
open the notes app
open the no entry sign picture
nahi samjha, phir se dikhao
naya tab kholo
play No Scrubs
play Nahi Milta by Bayaan
search for no sugar cake recipe
type no in the box
what does not allowed mean
how do I say no politely in an email
"""), ("save", """
save this page as a bookmark
save this song to my playlist
save the picture in Downloads
how much did I save this month
show me my saved passwords page
turn on battery saver
open the saver plan
search for how to save tax
search for how to save water
type save the date in the title
write don't save it for later as the heading
open the Save the Children website
open the file I saved yesterday
save her number as Riya office
""")) for x in _lines(text)]

KINDS = {"stop": STOP, "leave": LEAVE, "no": NO, "don't save": DONT_SAVE, "save": SAVE, "ordinary": [x for _, x in ORDINARY]}
WANTED = {"stop": 150, "leave": 60, "no": 60, "don't save": 40, "save": 40, "ordinary": 120}


class TheLines(unittest.TestCase):
    def test_all_of_them_are_there_once_each(self):
        self.assertEqual({k: len(v) for k, v in KINDS.items()}, WANTED)
        for kind, lines in KINDS.items():
            self.assertEqual(sorted({x for x in lines if lines.count(x) > 1}), [], kind)
        self.assertEqual({k for k, _ in ORDINARY}, {"running", "idle", "question", "save"})

    def test_no_line_is_wanted_both_ways(self):
        asked = {x.lower() for k in KINDS if k != "ordinary" for x in KINDS[k]}
        self.assertEqual(asked & {x.lower() for x in KINDS["ordinary"]}, set())
        self.assertEqual({x.lower() for x in SAVE} & {x.lower() for x in DONT_SAVE}, set())

    def test_the_hindi_is_written_as_the_hearing_writes_it(self):
        every = [x for lines in KINDS.values() for x in lines]
        self.assertTrue(all(unicodedata.normalize("NFC", x) == x for x in every))
        self.assertGreaterEqual(sum(any("\u0900" <= c <= "\u097f" for c in x) for x in every), 20)


if __name__ == "__main__":
    unittest.main()
