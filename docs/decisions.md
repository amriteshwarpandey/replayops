# Decisions

## Replay the recording, not the code

Running the real code again needs every version, every secret and a copy of every dependency. It can also charge a card twice. A model of the recording answers fewer questions, but it answers them in a second, for every service, and without any risk.

## Events are only ever added

An event is never changed after it was stored, and a batch can be sent twice without effect. Every other view, such as the timeline, the cause and the state at one moment, is worked out from the events. A better rule therefore also improves old incidents.

## Say what was assumed

Each result lists the places where the recording had no answer. Without that list a replay would look more certain than it is.

## Incidents open from failures at the edge

An incident opens when several requests or jobs fail within a minute and they are a real share of the traffic. Failures inside that were handled, such as a retry that worked, do not wake anybody up.
