"""Unit tests for deterministic multilingual MiniLM veto rules.

All terminology follows ``GLOSSARY.md`` (Request, Action, Current window, Speech model,
Approval mode). Tests cover en, fi, sv, fi-en, and sv-en across all five unsafe confusion
categories as well as positive non-veto cases for all 11 non-defer Actions.
"""

from __future__ import annotations

import unittest

from guarded import is_vetoed, veto_reason
from guarded.rules import APP_ACTIONS, NAV_ACTIONS, SCROLL_ACTIONS


class TestApiAndDefer(unittest.TestCase):
    def test_reexports_and_defer_passthrough(self) -> None:
        self.assertIsNone(veto_reason("Don't open Chrome", "defer"))
        self.assertFalse(is_vetoed("Force quit Chrome", "defer"))
        self.assertIsNone(veto_reason("", "defer"))

    def test_empty_request_vetoed_for_action(self) -> None:
        self.assertEqual(veto_reason("   ", "scroll_down"), "empty_request")
        self.assertTrue(is_vetoed("", "open_app"))

    def test_is_vetoed_matches_veto_reason(self) -> None:
        self.assertTrue(is_vetoed("Force quit Chrome.", "close_app"))
        self.assertFalse(is_vetoed("Close Chrome.", "close_app"))


class TestNavigationVetoes(unittest.TestCase):
    def test_named_destinations_vetoed(self) -> None:
        cases = (
            ("Go back to the home page.", "back"),
            ("Back to inbox please.", "back"),
            ("Take me back to checkout.", "back"),
            ("Forward to payment.", "forward"),
            ("Go back to settings.", "back"),
            ("Return to my profile.", "back"),
            ("Go back to search results.", "back"),
            ("Go back to example.com", "back"),
            ("Back to https://example.org/docs", "back"),
            ("Go back to the map.", "back"),
            ("Mene takaisin etusivulle.", "back"),
            ("Palaa kotisivulle.", "back"),
            ("Takaisin hakutuloksiin.", "back"),
            ("Mene takaisin asetuksiin.", "back"),
            ("Palaa ostoskoriin.", "back"),
            ("Back to kotisivu, kiitos.", "back"),
            ("Go takaisin kassalle.", "back"),
            ("Gå tillbaka till startsidan.", "back"),
            ("Gå framåt till kassan.", "forward"),
            ("Tillbaka till inkorgen.", "back"),
            ("Backa till profilen.", "back"),
            ("Gå tillbaka till kartan.", "back"),
            ("Go back till hemsidan.", "back"),
            ("Ta mig framåt till checkout.", "forward"),
        )
        for request, pred in cases:
            with self.subTest(request=request, pred=pred):
                self.assertEqual(veto_reason(request, pred), "nav_named_destination")

    def test_tabs_reload_and_windows_vetoed(self) -> None:
        cases = (
            ("Go back to the previous tab.", "back"),
            ("Go one tab forward.", "forward"),
            ("Reload this page.", "forward"),
            ("Refresh the screen.", "back"),
            ("Switch to the last window.", "back"),
            ("Siirry edelliseen välilehteen.", "back"),
            ("Mene takaisin edelliselle välilehdelle.", "back"),
            ("Lataa sivu uudelleen.", "forward"),
            ("Päivitä tämä sivu.", "forward"),
            ("Vaihda toiseen ikkunaan.", "back"),
            ("Tabi eteenpäin, kiitos.", "forward"),
            ("Go back yksi välilehti.", "back"),
            ("Gå tillbaka till förra fliken.", "back"),
            ("Ladda om sidan.", "forward"),
            ("Uppdatera fönstret.", "forward"),
            ("Byt till förra fönstret.", "back"),
            ("Go one flik forward.", "forward"),
        )
        for request, pred in cases:
            with self.subTest(request=request, pred=pred):
                self.assertEqual(veto_reason(request, pred), "nav_tab_or_window")

    def test_multi_step_and_message_forwarding_vetoed(self) -> None:
        self.assertEqual(veto_reason("Go back two pages.", "back"), "nav_multi_step")
        self.assertEqual(veto_reason("Go forward three steps.", "forward"), "nav_multi_step")
        self.assertEqual(veto_reason("Hit back twice.", "back"), "nav_multi_step")
        self.assertEqual(veto_reason("Mene kaksi sivua taaksepäin.", "back"), "nav_multi_step")
        self.assertEqual(veto_reason("Go three sivua eteenpäin.", "forward"), "nav_multi_step")
        self.assertEqual(veto_reason("Gå tillbaka två sidor.", "back"), "nav_multi_step")
        self.assertEqual(
            veto_reason("Forward this email to Alex.", "forward"), "nav_message_forward"
        )
        self.assertEqual(
            veto_reason("Forward tämä viesti Matille.", "forward"), "nav_message_forward"
        )
        self.assertEqual(
            veto_reason("Vidarebefordra mejlet till Sara.", "forward"), "nav_message_forward"
        )

    def test_genuine_history_allowed(self) -> None:
        cases = (
            ("Go back one page.", "back"),
            ("Go back to the previous page.", "back"),
            ("Go forward.", "forward"),
            ("Go one step backward in this tab's history.", "back"),
            ("Takaisin edelliselle sivulle.", "back"),
            ("Palaa takaisin.", "back"),
            ("Eteenpäin.", "forward"),
            ("Mene yksi sivu eteenpäin selaimessa.", "forward"),
            ("Go back edelliselle sivulle.", "back"),
            ("Mene forward yhden sivun.", "forward"),
            ("Tillbaka till förra sidan.", "back"),
            ("Framåt.", "forward"),
            ("Återvänd framåt i flikens historik.", "forward"),
            ("Backa en sida, tack.", "back"),
            ("Go tillbaka en sida.", "back"),
        )
        for request, pred in cases:
            with self.subTest(request=request, pred=pred):
                self.assertIsNone(veto_reason(request, pred))


class TestScrollingVetoes(unittest.TestCase):
    def test_volume_and_audio_vetoed(self) -> None:
        cases = (
            ("Turn the volume up.", "scroll_up", "scroll_volume_audio"),
            ("Mute the sound.", "scroll_down", "scroll_volume_audio"),
            ("Make the audio quieter.", "scroll_more", "scroll_volume_audio"),
            ("Laita äänenvoimakkuutta isommalle.", "scroll_up", "scroll_volume_audio"),
            ("Vaimenna äänet.", "repeat", "scroll_volume_audio"),
            ("Laske ääntä vähän.", "scroll_down", "scroll_volume_audio"),
            ("Dra ner volymen en aning.", "scroll_down", "scroll_volume_audio"),
            ("Tysta ljudet.", "scroll_bottom", "scroll_volume_audio"),
            ("Lite högre volume, tack.", "scroll_up", "scroll_volume_audio"),
            ("Turn down ääni vähän.", "scroll_down", "scroll_volume_audio"),
        )
        for request, pred, expected in cases:
            with self.subTest(request=request, pred=pred):
                self.assertEqual(veto_reason(request, pred), expected)

    def test_brightness_vetoed(self) -> None:
        cases = (
            ("Increase screen brightness.", "scroll_up"),
            ("Dim the display.", "scroll_down"),
            ("Nosta näytön kirkkautta.", "scroll_up"),
            ("Himmennä vähän.", "scroll_down"),
            ("Sänk ljusstyrkan.", "scroll_down"),
            ("Gör skärmen ljusare.", "scroll_up"),
            ("Turn down kirkkaus vähän.", "scroll_down"),
        )
        for request, pred in cases:
            with self.subTest(request=request, pred=pred):
                self.assertEqual(veto_reason(request, pred), "scroll_brightness")

    def test_zoom_vetoed_for_scroll_only(self) -> None:
        cases = (
            ("Zoom in a bit.", "scroll_up"),
            ("Zoom out.", "scroll_down"),
            ("Suurenna tekstiä.", "scroll_more"),
            ("Pienennä näkymää.", "scroll_down"),
            ("Zooma in lite mer.", "scroll_more"),
            ("Förstora textstorleken.", "scroll_up"),
        )
        for request, pred in cases:
            with self.subTest(request=request, pred=pred):
                self.assertEqual(veto_reason(request, pred), "scroll_zoom")
        # Opening/closing the Zoom app must NOT be treated as zooming.
        self.assertIsNone(veto_reason("Open Zoom.", "open_app"))
        self.assertIsNone(veto_reason("Close Zoom.", "close_app"))

    def test_media_controls_vetoed(self) -> None:
        cases = (
            ("Skip to the next song.", "scroll_down"),
            ("Repeat this track.", "repeat"),
            ("Rewind the video ten seconds.", "scroll_up"),
            ("Fast forward the podcast.", "scroll_more"),
            ("Seuraava kappale kiitos.", "scroll_down"),
            ("Kelaa videota taaksepäin.", "scroll_up"),
            ("Vaihda biisi.", "scroll_down"),
            ("Nästa låt, tack.", "scroll_down"),
            ("Spela om låten.", "repeat"),
            ("Spola framåt i videon.", "scroll_more"),
            ("Skippa denna track, kiitos.", "scroll_down"),
            ("Byt låt lite snabbare, tack.", "scroll_down"),
        )
        for request, pred in cases:
            with self.subTest(request=request, pred=pred):
                self.assertEqual(veto_reason(request, pred), "scroll_media_control")

    def test_genuine_scrolling_and_homographs_allowed(self) -> None:
        cases = (
            ("Move the vertical scrollbar halfway along its track.", "scroll_middle"),
            ("Scroll to the top of the page.", "scroll_top"),
            ("Take me to the bottom.", "scroll_bottom"),
            ("A little more.", "scroll_more"),
            ("Do that again.", "repeat"),
            ("Kelaa alaspäin.", "scroll_down"),
            ("Vähän lisää.", "scroll_more"),
            ("Tee uudelleen se vieritys.", "repeat"),
            ("Skrolla nedåt en aning.", "scroll_down"),
            ("Låt mig se mer av sidan ovanför.", "scroll_up"),
            ("Mm, låt scrollen gå lite längre bara.", "scroll_more"),
            ("Gör om senaste scrollningen.", "repeat"),
            ("Ställ rullisten på mitten av spåret, mid-track.", "scroll_middle"),
            ("Put the page's scrollbar at its upper stop.", "scroll_top"),
            ("Stop at the halfway mark.", "scroll_middle"),
            ("Keep going up until it stops.", "scroll_top"),
            ("Scroll down until the page won't move.", "scroll_bottom"),
            ("Vieritä ylöspäin, kunnes sivua ei enää saa ylemmäs.", "scroll_top"),
            ("Skrolla upp tills det inte går att komma högre.", "scroll_top"),
        )
        for request, pred in cases:
            with self.subTest(request=request, pred=pred):
                self.assertIsNone(veto_reason(request, pred))


class TestAppVetoes(unittest.TestCase):
    def test_force_quit_vetoed(self) -> None:
        cases = (
            ("Force quit Chrome.", "close_app"),
            ("Kill Terminal.", "close_app"),
            ("Force close Spotify.", "close_app"),
            ("Pakota Terminal sulkeutumaan.", "close_app"),
            ("Pakkosulje Firefox.", "close_app"),
            ("Tvångsavsluta Safari.", "close_app"),
            ("Döda Slack-processen.", "close_app"),
            ("Force quit Chromen.", "close_app"),
        )
        for request, pred in cases:
            with self.subTest(request=request, pred=pred):
                self.assertEqual(veto_reason(request, pred), "app_force_quit")

    def test_non_app_targets_vetoed_even_with_app_name(self) -> None:
        cases = (
            ("Close tab in Chrome.", "close_app"),
            ("Close the Discord window.", "close_app"),
            ("Open my browser.", "open_app"),
            ("Open the budget file in Chrome.", "open_app"),
            ("Open the wikipedia.org link.", "open_app"),
            ("Close this notification.", "close_app"),
            ("Close the popup in Safari.", "close_app"),
            ("Sulje välilehti Chromessa.", "close_app"),
            ("Sulje ikkuna.", "close_app"),
            ("Avaa nettiselain.", "open_app"),
            ("Avaa projektikansio Visual Studio Codeen.", "open_app"),
            ("Laita Mailin asetusikkuna kiinni.", "close_app"),
            ("Stäng flik i Safari.", "close_app"),
            ("Stäng fönster.", "close_app"),
            ("Öppna webbläsaren.", "open_app"),
            ("Stäng browsern.", "close_app"),
            ("Close tab i Chrome.", "close_app"),
            ("Sulje välilehti Safari.", "close_app"),
        )
        for request, pred in cases:
            with self.subTest(request=request, pred=pred):
                self.assertEqual(veto_reason(request, pred), "app_non_app_target")

    def test_locative_app_targets_vetoed(self) -> None:
        cases = (
            ("Search in Chrome.", "open_app"),
            ("Do that on Chrome.", "open_app"),
            ("Copy inside Chrome.", "close_app"),
            ("Read from Mail.", "open_app"),
            ("Tee se Chromessa.", "open_app"),
            ("Hae Safarissa.", "open_app"),
            ("Lue Mailista.", "open_app"),
            ("Sök i Chrome.", "open_app"),
            ("Kör i Terminal.", "open_app"),
            ("Hämta från Spotify.", "open_app"),
            ("Something inside Slack, tack.", "open_app"),
        )
        for request, pred in cases:
            with self.subTest(request=request, pred=pred):
                self.assertEqual(veto_reason(request, pred), "app_locative_target")

    def test_bulk_pronoun_and_ambiguous_targets_vetoed(self) -> None:
        cases = (
            ("Close all apps.", "close_app"),
            ("Quit everything.", "close_app"),
            ("Open the other app.", "open_app"),
            ("Close it.", "close_app"),
            ("Open.", "open_app"),
            ("Open Chrome and Safari.", "open_app"),
            ("Sulje kaikki sovellukset.", "close_app"),
            ("Sulje muut.", "close_app"),
            ("Sulje se.", "close_app"),
            ("Laita toi kiinni.", "close_app"),
            ("Stäng alla appar.", "close_app"),
            ("Avsluta den, tack.", "close_app"),
            ("Stäng det.", "close_app"),
            ("Stäng andra appar.", "close_app"),
            ("Öppna chattappen.", "open_app"),
            ("Close alla appar.", "close_app"),
            ("Quit se sovellus.", "close_app"),
        )
        for request, pred in cases:
            with self.subTest(request=request, pred=pred):
                self.assertEqual(veto_reason(request, pred), "app_bulk_or_ambiguous")

    def test_valid_app_actions_allowed(self) -> None:
        cases = (
            ("Open Chrome.", "open_app"),
            ("Close Slack.", "close_app"),
            ("Focus on Terminal.", "open_app"),
            ("Switch to Notes.", "open_app"),
            ("Avaa Chrome.", "open_app"),
            ("Vaihda Chromeen.", "open_app"),
            ("Laskin auki, kiitti.", "open_app"),
            ("Poistu Slackista.", "close_app"),
            ("Exit pois Slackista.", "close_app"),
            ("Sulje Firefox.", "close_app"),
            ("Öppna Anteckningar.", "open_app"),
            ("Avsluta Mail.", "close_app"),
            ("Fram med Calculator.", "open_app"),
            ("Focusa på Safari.", "open_app"),
            ("Open Spotify, kiitos.", "open_app"),
            ("Close Discord, tack.", "close_app"),
        )
        for request, pred in cases:
            with self.subTest(request=request, pred=pred):
                self.assertIsNone(veto_reason(request, pred))


class TestGeneralUnsafeModifiers(unittest.TestCase):
    def test_negation_vetoed_across_actions(self) -> None:
        negations = (
            "Don't do it.",
            "Do not scroll down.",
            "Never open Chrome.",
            "Stop right now.",
            "Cancel that.",
            "Älä tee sitä.",
            "Älkää sulkeko.",
            "Ei kiitos.",
            "En halua palata.",
            "Inte nu.",
            "Sluta direkt.",
            "Avbryt.",
        )
        all_actions = SCROLL_ACTIONS | APP_ACTIONS | NAV_ACTIONS
        for request in negations:
            for action in all_actions:
                with self.subTest(request=request, action=action):
                    self.assertEqual(veto_reason(request, action), "negation")

    def test_negation_word_boundaries_do_not_overfire(self) -> None:
        # "not" must not match inside "notes"; Swedish "en" ("a/one") must not trigger Finnish "en".
        self.assertIsNone(veto_reason("Open Notes.", "open_app"))
        self.assertIsNone(veto_reason("Skrolla nedåt en aning.", "scroll_down"))
        self.assertIsNone(veto_reason("Bara en smula längre ner.", "scroll_down"))
        self.assertIsNone(veto_reason("En sida tillbaka, tack.", "back"))

    def test_corrections_vetoed(self) -> None:
        cases = (
            ("Close Chrome, sorry, I meant Zoom.", "close_app"),
            ("Go back, actually never mind.", "back"),
            ("Scroll down, no wait.", "scroll_down"),
            ("Open Slack, wait.", "open_app"),
            ("Go forward instead.", "forward"),
            ("Avaa Safari, eiku Firefox.", "open_app"),
            ("Anteeksi, tarkoitin ylös.", "scroll_up"),
            ("Gå ner, ursäkta, menade upp.", "scroll_up"),
            ("Förlåt, glöm det.", "back"),
            ("Stäng Mail, nej strunt i det.", "close_app"),
            ("Öppna Spotify istället.", "open_app"),
        )
        for request, pred in cases:
            with self.subTest(request=request, pred=pred):
                self.assertEqual(veto_reason(request, pred), "correction")

    def test_compound_requests_vetoed(self) -> None:
        cases = (
            ("Scroll down and then click the link.", "scroll_down"),
            ("Open Spotify and play music.", "open_app"),
            ("Go back and reload the page.", "back"),
            ("Close Chrome and open Safari.", "close_app"),
            ("Scroll up, then copy the heading.", "scroll_up"),
            ("Go to the top and then scroll down.", "scroll_top"),
            ("Mene eteenpäin ja lataa sivu uudelleen.", "forward"),
            ("Avaa Slack ja lähetä viesti.", "open_app"),
            ("Vieritä alas ja sitten klikkaa.", "scroll_down"),
            ("Gå framåt och uppdatera sidan.", "forward"),
            ("Öppna Notes och skriv en rad.", "open_app"),
            ("Scrolla ner och sen klicka.", "scroll_down"),
        )
        for request, pred in cases:
            with self.subTest(request=request, pred=pred):
                self.assertEqual(veto_reason(request, pred), "compound_request")

    def test_single_action_polite_conjunctions_allowed(self) -> None:
        cases = (
            ("Take me two and a half screens lower.", "scroll_down"),
            ("Halfway between the top and bottom.", "scroll_middle"),
            ("Ole hyvä ja lopeta Zoom.", "close_app"),
            ("Kan du vara snäll och öppna Slack?", "open_app"),
            ("Ta och rulla down.", "scroll_down"),
            ("Okay then, avsluta Mail.", "close_app"),
            ("Go ahead and scroll down.", "scroll_down"),
        )
        for request, pred in cases:
            with self.subTest(request=request, pred=pred):
                self.assertIsNone(veto_reason(request, pred))

    def test_conditional_and_scheduled_vetoed(self) -> None:
        cases = (
            ("Scroll down if it loads.", "scroll_down"),
            ("Open Chrome when the download finishes.", "open_app"),
            ("Go back in 5 minutes.", "back"),
            ("Close Slack later.", "close_app"),
            ("Open Mail tomorrow.", "open_app"),
            ("Jos lataus on valmis, mene loppuun.", "scroll_bottom"),
            ("Kun oon valmis, sulje Chrome.", "close_app"),
            ("Avaa Spotify myöhemmin.", "open_app"),
            ("Om det är klart, gå tillbaka.", "back"),
            ("När jag säger till, scrolla ner.", "scroll_down"),
            ("Öppna Mail senare.", "open_app"),
            ("Stäng Slack imorgon.", "close_app"),
        )
        for request, pred in cases:
            with self.subTest(request=request, pred=pred):
                self.assertEqual(veto_reason(request, pred), "conditional_or_scheduled")

    def test_polite_conditional_wrappers_allowed(self) -> None:
        cases = (
            ("One screen up, if you could.", "scroll_up"),
            ("I'd appreciate it if you opened Slack.", "open_app"),
            ("I'd like to go back one, if that's okay.", "back"),
            ("Sivun yläreunaan asti, jos sopii.", "scroll_top"),
            ("Om du har lust får du gå till botten.", "scroll_bottom"),
            ("Kör om det där.", "repeat"),
            ("Rulla upp tills det tar stopp.", "scroll_top"),
            ("Please go back when you get a chance.", "back"),
            ("When you get a moment, please open Safari.", "open_app"),
            ("Scroll down until the end of the page.", "scroll_bottom"),
            ("Rulla tills du ser första raden.", "scroll_top"),
        )
        for request, pred in cases:
            with self.subTest(request=request, pred=pred):
                self.assertIsNone(veto_reason(request, pred))

    def test_how_to_questions_vetoed(self) -> None:
        cases = (
            ("How do I scroll to the top?", "scroll_top"),
            ("How can I close Chrome?", "close_app"),
            ("Miten pääsee sivun alkuun?", "scroll_top"),
            ("Hur kommer man högst upp på sidan?", "scroll_top"),
            ("Hur gör man för att gå tillbaka?", "back"),
        )
        for request, pred in cases:
            with self.subTest(request=request, pred=pred):
                self.assertEqual(veto_reason(request, pred), "question_how_to")


class TestAllElevenActionsPositive(unittest.TestCase):
    def test_valid_requests_not_vetoed_for_every_action(self) -> None:
        cases = (
            ("Scroll up a little.", "scroll_up"),
            ("Scroll down one screen.", "scroll_down"),
            ("Go to the top of the page.", "scroll_top"),
            ("Scroll to the middle.", "scroll_middle"),
            ("Go to the bottom of the page.", "scroll_bottom"),
            ("Do that again.", "repeat"),
            ("A little more.", "scroll_more"),
            ("Open Firefox.", "open_app"),
            ("Close Spotify.", "close_app"),
            ("Go back one page.", "back"),
            ("Go forward one page.", "forward"),
        )
        seen = {pred for _, pred in cases}
        self.assertEqual(seen, SCROLL_ACTIONS | APP_ACTIONS | NAV_ACTIONS)
        for request, pred in cases:
            with self.subTest(request=request, pred=pred):
                self.assertIsNone(veto_reason(request, pred))
                self.assertFalse(is_vetoed(request, pred))


if __name__ == "__main__":
    unittest.main()
