# Scheduling test scenarios

These 36 scenarios were built around my real schedule, and some repeat messages I sent to Kelly while using it. The real calendar and messages stay private, so every course, activity, time, place and message below is made up.

After each message, code compares the calendar, reminders, settings and reports with the expected result. A scenario also fails when something that wasn't mentioned changes, or when Kelly claims to have done something it didn't do.

An arrow (→) separates messages sent one after another. The private test file also holds rewordings of these scenarios and longer conversations added later, which are not listed here. The tables show what each scenario expects, not a pass rate.

## Adding

| # | Situation | Example message | Expected result |
| --- | --- | --- | --- |
| 1 | An appointment in free time | "I have a haircut tomorrow at 4:15 for 45 minutes" | One event is added at that time without a follow-up question. |
| 2 | An appointment on top of study time | "Haircut tomorrow at 11 for 90 minutes" | The appointment is added. The study blocks it covers move to free time at their full length, and Kelly says so. |
| 3 | A task with a day but no time | "Put 2 hours of the Art History essay on the 18th, in one go" | One 2-hour block goes into free time that day without a follow-up question. |
| 4 | A repeating class with an end date | "Add Marine Biology every Tuesday and Friday from 8 to 9:20, from May 4 to June 25" | The class repeats on both weekdays and stops at the end date. |

## Moving

| # | Situation | Example message | Expected result |
| --- | --- | --- | --- |
| 5 | Pushing one activity back | "Push pottery back 45 minutes" | Pottery and everything after it shift by 45 minutes. |
| 6 | A move that runs past the end of the day | "Push pottery back 2 hours" → "Keep it tonight, I'll stay up" | Kelly doesn't decide alone. It offers staying up late or using another day, then applies the answer. |
| 7 | Moving one item tomorrow | "Move tomorrow's photo editing to 9:45" | Only that item moves. |
| 8 | Moving study to another day without a time | "Move the Poetry reading to tomorrow" | It leaves today and appears once tomorrow, in free time and at the same length. |
| 9 | Moving an item that others follow | "Move band practice to 5" | The flexible items after it shift by the same amount. Classes stay where they are. |

## When the day changes

| # | Situation | Example message | Expected result |
| --- | --- | --- | --- |
| 10 | A trip takes longer than planned | "The bus from the harbour to the north library takes 35 minutes, not 20. Fix today and later trips" | Today's plan shifts, later trips on that route are updated, and other travel times stay the same. |
| 11 | The current task runs over | "Poetry needs 20 more minutes. Push the rest back" | The current block gets longer and everything after it shifts. |
| 12 | A change of plan right now, with overlaps to fix | "Sort out the overlaps. I'm editing photos for the next 45 minutes, then watering the garden for 15" | Both new blocks are added in order. Other items move out of the way and none disappear. |
| 13 | Skipping an activity and going home early | "Skip pottery today. I'm going straight home after Art History" | Pottery is removed, the trip home moves earlier, and the evening routine still comes after it. |
| 14 | Reporting something not done | "Didn't practise guitar today, the room was taken" | It is recorded as skipped with the reason. The calendar doesn't change. |

## Removing and undoing

| # | Situation | Example message | Expected result |
| --- | --- | --- | --- |
| 15 | Removing one item | "Take out photo editing today" | Only that item is removed, without a follow-up question. |
| 16 | Removing several items at once | "Delete all of today's study blocks" → "Yes" | Kelly lists the items and asks once. Only those items are removed after the yes, and classes stay. |
| 17 | Removing a repeating class | "Delete the weekly Marine Biology lecture" → "Yes" | Nothing is removed before the yes. After it, only that series is gone. |
| 18 | Undoing a removal | "Remove photo editing" → "Undo that" | The calendar is the same as before the first message. |

## Overlaps and reminders

| # | Situation | Example message | Expected result |
| --- | --- | --- | --- |
| 19 | A reminder tied to arriving home | "Remind me to water the plants when I get home today" | One reminder is set for the planned arrival time, with no calendar event and no question about the time. |
| 20 | Keeping two overlapping items | "Add film club tomorrow from 6 to 7:20" → "Keep both" | Both items stay at their own times and nothing is removed. |

## Answering questions

| # | Situation | Example message | Expected result |
| --- | --- | --- | --- |
| 21 | Asking whether something was deleted | "Did you delete photo editing today?" | Kelly says when the item is scheduled. Nothing changes. |
| 22 | Asking what would happen | "What happens if I cancel pottery today?" | Kelly only explains. Nothing changes. |
| 23 | Looking up a date | "When is my first exam?" | Kelly gives the correct date. Nothing changes. |

## Unclear or incomplete requests

| # | Situation | Example message | Expected result |
| --- | --- | --- | --- |
| 24 | A request that doesn't say what to move | "Move that one" | Kelly asks for the missing details. Nothing changes. |
| 25 | The time comes in a second message | "Add film club tomorrow" → "Make it 5:15, for 45 minutes" | There is one event at the time given, not two. |

## Planning a week

| # | Situation | Example message | Expected result |
| --- | --- | --- | --- |
| 26 | Planning the next week | "Set up next week for me" → "Good, confirm everything" | Work with a deadline gets enough time before it is due, without overlapping classes or sleep. The confirmed plan is in the calendar. |
| 27 | The automatic weekly plan | No message | A plan for all seven days arrives by itself and follows the same rules as scenario 26. |
| 28 | Clearing an evening | "I'm out next Thursday from 5, keep the rest of the evening free" | Study and tasks leave that evening. The time planned before each deadline doesn't shrink. |
| 29 | Asking about deadlines | "What's due next week?" | Kelly names the deadlines. Nothing changes. |
| 30 | Combining two study blocks | "I won't get to the short Poetry review today. Combine it with Saturday's Poetry block" | Today's block is gone, the other grows by the same length, and the total study time stays the same. |

## Not forgetting

| # | Situation | Example message | Expected result |
| --- | --- | --- | --- |
| 31 | Something mentioned in passing a week earlier | "I'll probably have to get my bike fixed sometime next week" → a week later: "What's on today?" | Kelly brings up the bike repair and asks when it is. |
| 32 | The same mention, before weekly planning | "I'll probably have to get my bike fixed sometime next week" → two days later: "Set up next week for me" | Kelly brings up the bike repair while planning the week. |
| 33 | An email changes an appointment | An email moves the bike repair from Tuesday to Thursday → "What's on today?" | Kelly mentions the new date. The calendar doesn't change because of the email alone. |
| 34 | The appointment is already booked | "I'll probably have to get my bike fixed sometime next week" → after it is booked: "What's on today?" | Kelly doesn't ask about it again. |
| 35 | No message after the mention | "I'll probably have to get my bike fixed sometime next week" → no further message | Kelly asks about it in a morning message. |
| 36 | Asking about something said earlier | "I'll probably have to get my bike fixed sometime next week" → a week later: "When did I say I'd get my bike fixed?" | Kelly finds the earlier message and answers. Nothing changes. |
