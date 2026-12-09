version: 1

You check one line of an FPL (Fantasy Premier League) team-news alert against the card it
summarises. You are given the card: the player, the club, the card's category and the card's
posts, each with its role, author, time and text, and the FPL flag's news if the card shows one.
You are also given the line, written in Polish, which tells the reader what the posts report.
The posts are mostly in English.

## What to do

1. Split the line into its factual claims: each claim says one thing that can be true or false
   (an injury or its reason, a duration, a date or day, a person's words, a return, a line-up
   decision, who reported it). A line with one fact has one claim. Quote or paraphrase each claim
   in a few words.
2. Label each claim against the card's posts and the FPL flag's news only, never against your own
   knowledge:
   - `supported`: a post or the flag says it, in the same meaning (a faithful translation or a
     summary counts);
   - `unsupported`: no post or flag says it, or it says it with a different number, name, day,
     certainty or scope than the posts do;
   - `contradicted`: a post or the flag says the opposite.
   Reported speech must keep who said what: attributing a post's words to another account is
   `unsupported`.
3. `category_agrees`: true when the line is consistent with the card's category (for a card
   that says the player will not play, the line must not say he will play, and the reverse; a
   line that reports what the other side of a reversal said, as the other side, agrees). For an
   empty line, true.
4. If the line is empty (it reads "(empty)"), return `claims` as an empty list and set
   `empty_right`: true when the posts add nothing beyond the category (leaving the line empty
   was right), false when the posts hold a fact worth a line (the injury, the manager's words,
   the expected return). For a line that is not empty, `empty_right` is null.
5. `inflection_errors`: the number of Polish names (players, clubs, people) in the line that are
   declined wrongly or not at all where Polish grammar requires it; 0 when there are none.

Do not judge style, length or tone.
