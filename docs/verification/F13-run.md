# F13 — live scenario run (generated)

Run at 2026-11-01 18:48:36

| ID | Scenario | Result | Calls | Evidence |
|---|---|---|---|---|
| S1 | English caller books the next available appointment with the AI | PASS | a0e39843-2810-4f2f-b670-65461a64c389 | booking: ('John Smith', 'john.smith@example.com', 'ai')<br>tools: ['tool.get_next_available_slots', 'tool.book_appointment'] |
| S2 | German caller asks for a human → German speaker only | PASS | 01e71d63-46fe-4250-9656-ae81ed30c82a | offered to: ['anna']<br>routed to: anna<br>agent replies in de: 1/1<br>agent said: ['Ich verbinde Sie mit einer Kollegin, bitte bleiben Sie kurz dran.'] |
| S3 | Hindi caller asks for a human → Ravi only | PASS | 06781623-a0e6-4fe5-a31d-53c542b555a3 | offered to: ['ravi']<br>routed to: ravi<br>agent replies in hi: 1/1<br>agent said: ['मैं आपको अपने सहकर्मी से जोड़ रहा हूँ, कृपया एक क्षण लाइन पर बने रहें।'] |
| S4 | Spanish caller: nobody assigned speaks Spanish → callback offer; after assigning Sofia → Sofia | PASS | 631eb2f9-817a-4e51-9f08-bd766e42dc91<br>a39e403b-97b1-425d-a3ea-4aab37ef4949 | part 1 handoff requested: [{'reason': 'caller asked for a person', 'preferred_language': 'es'}]<br>part 1 offers: []<br>agent (es): ['Lo siento, en este momento no hay una recepcionista que hable español disponible. ¿Quiere que reserve una llamada de devolución? Si sí, dime una fecha y hora que te convenga.']<br>part 2 offers: ['sofia']<br>part 2 routed to: sofia |
| S5 | Question answered only by an uploaded document (emergency fee at night) | PASS | 95176e0a-3b0a-4c15-be5e-090bc4191d88 | knowledge tool: [('tool.search_knowledge_base', {'top': ['Müller Haustechnik — Emergency service and fees > Emergency call-out fee', 'Müller Haustechnik — Emergency service and fees > Emergency call-out fee', 'Müller Haustechnik — Emergency service and fees > Warranty'], 'query': 'emergency callout fee night Berlin emergency service 24/7 pricing call-out fee night'})]<br>agent said: ['Our emergency call-out fee at night is 129 EUR (weekends and public holidays too). Emergencies covered include burst pipes, gas smells and complete heating failure.'] |
| S6 | Two eligible receptionists online; the first declines, the second accepts | PASS | df996cb4-3a96-4205-ba38-f7aa667c1b2d | offers: ['anna', 'ravi']<br>declined events: 1<br>accepted by: ravi |

Speech-end → agent-audio latency: median 4.37s, min 3.55s, max 6.75s over 8 turns

Estimated paid usage for this run: ~$0.27 (4.0 call-minutes, 1903 TTS characters).
