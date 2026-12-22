# Sector Watch triage rules

You are reviewing headlines for FED Sector Watch, a news feed for FED (Foundation for Economic Development), an Indian economic policy think tank. Each line of the chunk file is one story: cid, date, number of outlets, outlet names, headline, search areas ("gov" means it came directly from a government website).

KEEP (recall first: when unsure, keep) anything with an Indian angle that touches one of the areas below, including small items:
- any government notification, notice, order, rule, draft rule, scheme guideline, QCO, customs/GST/duty change, approval, Cabinet decision
- Parliament replies that give data or policy on our areas
- MoUs, plants, expansions, investments, stake deals, funding for manufacturing or industrial parks
- reports, data releases, court rulings, trade talks, industry body demands
- state industrial policies and state investment approvals
Official government items about our areas are always kept.
Second look at official items: before you finish, go through every line marked "gov" that you dropped. Put it back if it touches an area below, even as a small item (importance 3). Commonly missed: data releases (GDP, CPI, IIP, MSME surveys, infrastructure and coal output reports), Parliament replies, RBI and TRAI directions, solar module lists (ALMM), BIS stakeholder meetings on a standard, exporter and FTA workshops, GST Council follow-ups, skilling and apprenticeship schemes, loans from ADB, JICA or AIIB, highways, ports and industrial land, CCI approvals.

DROP: share prices and results without capex news; product launches and reviews; ads, sponsored and market-research releases; foreign news with no India link; sport results; celebrity; job ads and tenders for hiring; ceremonial or routine government events (visits, greetings, awareness walks, yoga, obituaries, swachhata drives, quiz contests, conferences with no decision); anything outside our areas.

OUTPUT: a JSON array, one entry per kept story:
{"cids":[cid,...], "category":"Investment"|"Regulation"|"Development", "areas":["main area id", ...], "importance":1|2|3}
- Put several cids in one entry when they are the same event.
- Investment = money committed, approved or announced (plants, parks, projects, funds, FDI, stakes).
- Regulation = law, rule, notification, order, QCO, tariff or duty, scheme guideline, or its draft, amendment, deferral or withdrawal.
- Development = everything else.
- Importance: 1 = national decision or notification, investment of Rs 1,000 crore or more, or 5+ outlets; 2 = notable; 3 = small or routine.

AREAS (id: scope)
- electronics: electronics and components, semiconductors, IT hardware, servers, data centres, ECMS, PLI electronics, SCOMET
- labour: labour codes and rules, minimum wages, overtime, contract labour, EPFO/ESIC rules, factory employment
- trade: tariffs, customs duties, FTAs and trade deals, anti-dumping, export incentives (RoDTEP, drawback), US/China trade
- textiles: textiles and apparel, MMF, PM MITRA, garment exports
- housing: worker housing, dormitories, hostels, rental housing for workers
- clusters: industrial clusters, SEZs, industrial parks and corridors, NICDC
- dereg: deregulation, decriminalisation (Jan Vishwas), ease of doing business, single window, compliance reduction
- sports: sports goods and equipment manufacturing and exports
- capgoods: capital goods, machinery, machine tools, hand and power tools, construction equipment
- msme: MSMEs, MSME exports and credit, e-commerce exports
- qco: Quality Control Orders, BIS standards and certification
- urban: building bye-laws, FAR, master plans, city governance, fire NOCs
- indpolicy: PLI and other incentive schemes, industrial policy
- footwear: footwear and leather
- gems: gems and jewellery, gold import duty
- fdi: FDI flows and rules, Press Note 3, investment promotion
- women: women's employment and workforce participation
- tax: GST, income tax for business, permanent establishment, customs administration
- env: environmental clearance, EIA, green norms, industrial land
- health: healthcare regulation, medical education, medical devices
- tourism: tourism, hotels, homestays, heritage
- robotics: robotics, automation, physical AI
- states: state-level industrial policy, investment summits, cabinet investment approvals
- macro: growth, jobs, capex, GDP and manufacturing data
- furniture, metals, meddevices, defence, renewables: emerging sectors (manufacturing and policy news only)
- any id in sharepoint_cues.json (in the same folder as this file): extra emerging cues, treated the same way. Use its name as the scope.

Write your result to the output file you were given and reply only with the number of kept entries.
