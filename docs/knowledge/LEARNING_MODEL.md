# Learning model: shared content, forgetting and mastery scoring

Status: **design proposal** (2026-11-22). To be built in the learning service (mastery) and the knowledge service (originals and evidence).
Principle: the AI only writes questions and grades them against a fixed rubric. The numbers are computed by code, with the formulas below.

## 1. The same content in several sources (for example STA301 and a statistics textbook)

**Separate "sources" from "concepts". Mastery belongs to a concept, not to a source.**

```
Concept map (topic pages, one per concept, independent of the source)
  Conditional probability ──prerequisite──▶ Bayes' theorem ──prerequisite──▶ Bayesian inference
        ▲ covers (weight, depth)       ▲ covers                    ▲ covers
  STA301 week 3 slides           STA301 Test 1 question 3    Hogg textbook 1.4, ch. 11
  (course: STA301)               (evidence)                  (textbook: self-study next term)
```

- **A course is one view of the concept map**: STA301 is a list that says "these concepts, with these weights" (syllabus, weeks, exam weights).
- **Reading a textbook**: concepts are extracted per chapter and matched with the existing ones.
  - The same name or alias, or a high semantic similarity (about 0.8 or more), makes a "same concept" candidate that the owner or Kelly confirms.
  - The same concept: only a `covers` link is added, no new page.
  - A new concept: a new topic page, linked to its prerequisites.
  - The same concept in more depth: a sub-concept (`part_of`), for example "Bayes' theorem · continuous case".
- **Evidence is collected on the concept too.** A problem solved for STA301 and one from the textbook are both evidence for "Bayes' theorem".
  - Studying more with the textbook therefore raises the STA301 mastery as well, which is right: more is known.
  - The same evidence is never counted twice.
- **Duplicate originals**
  - The same file has the same hash and is skipped already (implemented).
  - Slides that differ only by edition will later be grouped by similarity as "another edition of the same source". Nothing is deleted.

## 2. Forgetting: a record says 100%, but three years have passed

### What research shows

- **Forgetting is fast at first and then slows down, and a power curve fits real data better than an exponential one.** FSRS (the current review algorithm of Anki) computes retrievability as `R(t) = (1 + 19/81 · t/S)^(-0.5)`. S (stability) is the number of days until the chance of recall drops to 90%. Every successful review increases S, and recalling something that was nearly forgotten increases it more (the spacing effect).
- **Duolingo's half-life regression (HLR, Settles & Meeder 2016)** predicts a half-life per word from the learning history and computes the chance of recall as `p = 2^(-elapsed/half-life)`. The error was almost half that of the earlier method (Leitner).
- **Meta-analysis of skill decay (Arthur et al. 1998)**: the loss grows with the time without use, with an effect size of about −1.4 after more than a year. Cognitive and accuracy tasks are forgotten more than physical and speed tasks. A 2025 meta-analysis: procedural skills lose half of the gain in accuracy after about 6.5 months.
- **Bahrick's work on long-term memory**: content that was practised a great deal lasts for decades (permastore). High-school algebra was still there after 50 years for people who went on to calculus or beyond and so kept using it. **Using something is reviewing it.**

### Design

Each concept has two numbers.

| | Meaning | Does it go down? |
|---|---|---|
| **Level reached** | the best ability shown by evidence (IRT θ, section 3) | no (a record) |
| **Memory state** | stability S, date of the last check, current retrievability R(t) | yes, over time |

- **Current mastery** = the level reached, reduced by the retrievability. The screen also shows how reliable it is (checked recently / estimated / old).
- **What changes S**, strongest first
  1. Recalling the answer in an exam question or a check quiz → a large increase. A wrong answer lowers S and the level is computed again.
  2. Real use (an assignment, code, another course, explaining it to someone) → implicit review, a medium increase.
  3. Only reading it again → hardly counts, because nothing was recalled.
- **Prerequisites**: using a concept counts as a weak review of its prerequisites (Bahrick's algebra effect).
- **Starting values by kind of knowledge**: facts are forgotten quickly, understanding at a medium rate, procedures and coding skills slowly, so S starts and grows differently. Real results then fit these values to the person.
- **"Needs a check"**: when R of an important concept falls below 0.8, it is marked. Kelly gives a quiz of two or three questions or proposes a review block to the planner. The result updates S and the level.
- **Example (three years without use)**: level 100%, S = 60 days → `R(1095 days) = (1 + 0.2346 × 1095/60)^(-0.5) ≈ 0.44`. Now about 44%, "old · needs a check". Three quiz questions show the real level.
- **What lasts**: a concept recalled many times over months has an S of several years, so it is shown as long-lasting by itself.

## 3. Scoring mastery

```
Field (Statistics)            breadth: share of the field's reference map that is mastered / depth: highest level mastered
 └ Course (STA301)            weighted mean of concept mastery (weights = lecture time and exam weights)
    └ Concept (Bayes' theorem)   level θ (IRT) × memory state R(t)
       └ Evidence             exam questions, check questions, assignments, use (difficulty, kind, hints, time)
```

**Evidence and how much it counts**

| Evidence | Reliability | Notes |
|---|---|---|
| Official exam and quiz scores | high | with scores per question (Crowdmark), each question is linked to its concepts |
| Check questions (written by the AI) | high | answer and rubric are **fixed before** the attempt. Hints cost points. "I guessed" counts less |
| Assignments and real use | medium | mainly changes the memory state (S) |
| Progress (studied up to week N) | not mastery | only says what has been covered |
| Self-assessment | low | only a starting value when there is no evidence |

- **Level (θ)**: every question has a difficulty b (starts at 1 to 5, corrected by the real success rate). The chance of a right answer is `P = 1 / (1 + e^-(θ − b))`, and each attempt updates `θ ← θ + K·(result − P)`. A hard question answered right and an easy one answered wrong move it the most, so difficulty is weighted here.
- **Display**: the chance (0 to 100) of answering a question of medium difficulty (b = 3). With fewer than three pieces of evidence: "not known yet".
- **Stages**: not started / seen / learning / proficient / mastered.
  - Proficient: at least three questions of medium or higher difficulty, on different days, without hints.
  - Mastered: hard questions included, and right again after seven days or more.
- **Course**: a mean weighted by the concepts' weights only. Difficulty is already in θ; multiplying by it again would let one small hard concept decide the course score.
- **Field**: not the mean of the courses. The owner's concepts are matched with the **field's reference map** (marked from introductory to graduate level) and shown as breadth (%) and depth (level). A concept shared by several courses is counted once.

## Sources

- FSRS and the forgetting curve: https://expertium.github.io/Algorithm.html, https://open-spaced-repetition.github.io/ts-fsrs/classes/FSRS.html, https://borretti.me/article/implementing-fsrs-in-100-lines
- Settles & Meeder (2016), A Trainable Spaced Repetition Model for Language Learning: https://preview.aclanthology.org/fix_video/P16-1174.pdf, https://blog.duolingo.com/how-we-learn-how-you-learn
- Arthur et al. (1998), skill decay meta-analysis: https://Www.Gwern.net/doc/psychology/spaced-repetition/1998-arthur.pdf
- Procedural skill retention and decay (2025): https://pubmed.ncbi.nlm.nih.gov/40455501/
- Bahrick (1984), 50 years of Spanish: https://pubmed.ncbi.nlm.nih.gov/6242406/; summary of the algebra study: https://aft.org/node/10659
