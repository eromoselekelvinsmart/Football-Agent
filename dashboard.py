"""The talking point page: every main bet in a match, why, and what people think.

Run: streamlit run dashboard.py

Still to come in step 4: bankroll curve, ROI / hit rate / CLV tiles, open bets.
"""
from contextlib import closing

import streamlit as st

from football_agent import angles, config, opinions

TABS = {"popular": "Popular bets", "overlooked": "Overlooked bets", "parlay": "Same game parlays"}
CHOICES = {"pick": "I'd pick it", "avoid": "I'd avoid it"}
SAID = {"pick": "would pick it", "avoid": "would avoid it"}


@st.cache_data(ttl=60, show_spinner="Getting matches and odds...")
def load_matches(div: str) -> list[dict]:
    return angles.matches(div)


@st.cache_data(ttl=60, show_spinner="Working out the chances...")
def load_bets(match: dict) -> list[angles.Angle]:
    return angles.for_match(match)


def bet_card(con, match: dict, bet: angles.Angle, tally: dict | None, person: str) -> None:
    with st.container(border=True):
        st.subheader(bet.label)
        price = f"live odds **{bet.odds:.2f}**, " if bet.odds else ""
        st.markdown(f"Chance **{bet.chance:.0%}**, {price}worth it only above **{bet.fair_odds:.2f}**")
        if bet.group == "parlay":
            st.caption("People often pick this one" if bet.popular else "People often overlook this one")
        st.write(f"**Why pick it:** {bet.why}")
        st.write(f"**Why not:** {bet.risk}")

        if tally:
            st.warning(opinions.WARNING, icon="💬")
            votes = tally["pick"] + tally["avoid"]
            st.progress(tally["pick"] / votes, text=f"{tally['pick']} of {votes} would pick it")
            for (choice, reason), n in tally["same_opinion"].most_common(3):
                st.caption(f"{n} {'person' if n == 1 else 'people'}: {SAID[choice]}, {opinions.REASONS[reason].lower()}")
            for c in tally["comments"][:10]:
                st.text(f"{c['person']} ({SAID[c['choice']]}): {c['comment']}")

        with st.expander("Give your opinion"), st.form(f"{match['home']}-{match['away']}-{bet.key}", border=False):
            choice = st.radio("Your call", CHOICES, format_func=CHOICES.get, horizontal=True)
            reason = st.selectbox("Main reason", opinions.REASONS, format_func=opinions.REASONS.get)
            comment = st.text_input("Comment (optional)", max_chars=opinions.MAX_COMMENT)
            if st.form_submit_button("Save my opinion"):
                try:
                    opinions.save(con, match, bet, person, choice, reason, comment)
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.rerun()


def main() -> None:
    st.set_page_config(page_title="Football bets, talked over", page_icon="⚽")
    st.title("⚽ What would you pick?")
    st.caption("Paper bets only. Reasons and chances come from the numbers. Polls and comments come from people.")
    left, right = st.columns(2)
    div = left.selectbox("League", config.LEAGUES, format_func=config.LEAGUES.get)
    person = right.text_input("Your nickname", max_chars=opinions.MAX_NAME, help="Needed to vote. One vote per bet.")
    try:
        fixtures = [m for m in load_matches(div) if opinions.is_open(m)]
        if not fixtures:
            st.info("No upcoming matches in this league right now.")
            return
        i = st.selectbox("Match", range(len(fixtures)), format_func=lambda i: (
            f"{fixtures[i]['home']} v {fixtures[i]['away']}, {fixtures[i]['date']:%a %d %b} {fixtures[i]['time']} UK time"))
        match = fixtures[i]
        bets = load_bets(match)
    except (RuntimeError, ValueError) as exc:
        st.error(str(exc))
        return

    with closing(opinions.connect()) as con:
        tally, crowd = opinions.poll(con, match), opinions.suggest(con, match, bets)
        with st.container(border=True):
            st.subheader("The poll suggests: " + (crowd["suggestion"] or "nothing yet"))
            st.write(crowd["note"])
            st.warning(opinions.WARNING, icon="💬")
        for tab, group in zip(st.tabs(list(TABS.values())), TABS):
            with tab:
                for bet in (b for b in bets if b.group == group):
                    bet_card(con, match, bet, tally.get(bet.key), person)


main()
