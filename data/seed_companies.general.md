# Seed Company List (general): interns and new grads in every major

Starter list for `jobhunt seed` when `field` is set in `data/search-preferences.local.toml`.
It covers US employers that hire interns and new graduates across engineering, finance,
consulting, healthcare and medtech, aerospace and energy, industrials, consumer goods, retail
and tech, with Atlanta-area employers marked (Georgia Tech recruits at many of these).

Every row below was checked on 2026-12-09: the board's public JSON API answered HTTP 200 with at
least one open job (Greenhouse: `boards-api.greenhouse.io`, Lever: `api.lever.co`, Ashby:
`api.ashbyhq.com`, Workday: the career site's own `/wday/cxs/` listing endpoint), one request
per second, no login. For Greenhouse the board's own name was also compared with the company.
Verified is `yes` for all of them; a slug that did not answer was left out, never guessed.
Workday slugs are `tenant:instance:site`. Open-role counts are a snapshot and change daily.
Add your own employers as extra rows (same columns) or point `jobhunt seed --path` at your own file.

## Company table

| Company | Category | Platform | Slug | Verified | Why-fit |
|---|---|---|---|---|---|
| Fieldguide | accounting | ashby | fieldguide | yes | 38 open roles on 2026-12-09 |
| Vanta | accounting | ashby | vanta | yes | 49 open roles on 2026-12-09 |
| Anduril | aerospace | greenhouse | andurilindustries | yes | 2643 open roles on 2026-12-09; 70 intern/early-career titles |
| Astranis | aerospace | greenhouse | astranis | yes | 166 open roles on 2026-12-09; 37 intern/early-career titles |
| Boeing | aerospace | workday | boeing:wd1:EXTERNAL_CAREERS | yes | 815 open roles on 2026-12-09 |
| Chaos Industries | aerospace | greenhouse | chaosindustries | yes | 179 open roles on 2026-12-09; 1 intern/early-career titles |
| Epirus | aerospace | greenhouse | epirus | yes | 44 open roles on 2026-12-09 |
| Hermeus | aerospace | lever | hermeus | yes | 80 open roles on 2026-12-09; 20 intern/early-career titles |
| Mach Industries | aerospace | greenhouse | machindustries | yes | 192 open roles on 2026-12-09; 18 intern/early-career titles |
| Northrop Grumman | aerospace | workday | ngc:wd1:Northrop_Grumman_External_Site | yes | 3488+ open roles on 2026-12-09 |
| Relativity Space | aerospace | greenhouse | relativity | yes | 408 open roles on 2026-12-09; 9 intern/early-career titles |
| Rocket Lab | aerospace | greenhouse | rocketlab | yes | 551 open roles on 2026-12-09; 44 intern/early-career titles |
| RTX | aerospace | workday | globalhr:wd5:REC_RTX_Ext_Gateway | yes | 3657+ open roles on 2026-12-09 |
| Saronic | aerospace | ashby | saronic | yes | 322 open roles on 2026-12-09; 10 intern/early-career titles |
| Skydio | aerospace | ashby | skydio | yes | 186 open roles on 2026-12-09; 27 intern/early-career titles |
| SpaceX | aerospace | greenhouse | spacex | yes | 3405 open roles on 2026-12-09; 53 intern/early-career titles |
| Ursa Major | aerospace | greenhouse | ursamajor | yes | 137 open roles on 2026-12-09; 7 intern/early-career titles |
| Varda Space Industries | aerospace | greenhouse | vardaspace | yes | 115 open roles on 2026-12-09; 15 intern/early-career titles |
| Vast | aerospace | greenhouse | vast | yes | 200 open roles on 2026-12-09; 3 intern/early-career titles |
| Lucid Motors | automotive | greenhouse | lucidmotors | yes | 535 open roles on 2026-12-09; 40 intern/early-career titles |
| Nuro | automotive | greenhouse | nuro | yes | 91 open roles on 2026-12-09 |
| Zoox | automotive | lever | zoox | yes | 248 open roles on 2026-12-09; 22 intern/early-career titles |
| Capco | consulting | greenhouse | capco | yes | 703 open roles on 2026-12-09 |
| Thoughtworks | consulting | ashby | thoughtworks | yes | 45 open roles on 2026-12-09 |
| Coca-Cola | cpg | workday | coke:wd1:coca-cola-careers | yes | Atlanta-area employer; 189 open roles on 2026-12-09; 2 intern/early-career titles among the first 20 listed |
| Harry's | cpg | greenhouse | harrys | yes | 15 open roles on 2026-12-09 |
| Olipop | cpg | greenhouse | olipop | yes | 15 open roles on 2026-12-09 |
| Procter & Gamble | cpg | workday | pg:wd5:1000 | yes | 848 open roles on 2026-12-09; 2 intern/early-career titles among the first 20 listed |
| Crusoe | energy | ashby | crusoe | yes | 275 open roles on 2026-12-09; 6 intern/early-career titles |
| Fervo Energy | energy | greenhouse | fervoenergy | yes | 58 open roles on 2026-12-09 |
| Form Energy | energy | ashby | formenergy | yes | 185 open roles on 2026-12-09 |
| Helion Energy | energy | ashby | helion | yes | 59 open roles on 2026-12-09; 3 intern/early-career titles |
| Redwood Materials | energy | greenhouse | redwoodmaterials | yes | 99 open roles on 2026-12-09 |
| Sila Nanotechnologies | energy | lever | sila | yes | 208 open roles on 2026-12-09; 1 intern/early-career titles |
| Akuna Capital | finance | greenhouse | akunacapital | yes | 30 open roles on 2026-12-09; 1 intern/early-career titles |
| AQR Capital Management | finance | greenhouse | aqr | yes | 46 open roles on 2026-12-09 |
| Capital One | finance | workday | capitalone:wd12:Capital_One | yes | 2086+ open roles on 2026-12-09 |
| Clear Street | finance | greenhouse | clearstreet | yes | 27 open roles on 2026-12-09; 1 intern/early-career titles |
| Equifax | finance | workday | equifax:wd5:External | yes | Atlanta-area employer; 172 open roles on 2026-12-09 |
| Flow Traders | finance | greenhouse | flowtraders | yes | 45 open roles on 2026-12-09; 6 intern/early-career titles |
| Global Payments | finance | workday | tsys:wd1:TSYS | yes | Atlanta-area employer; 523 open roles on 2026-12-09; 1 intern/early-career titles among the first 20 listed |
| Hudson River Trading | finance | greenhouse | wehrtyou | yes | 84 open roles on 2026-12-09; 9 intern/early-career titles |
| IMC Trading | finance | greenhouse | imc | yes | 140 open roles on 2026-12-09; 17 intern/early-career titles |
| Jump Trading | finance | greenhouse | jumptrading | yes | 74 open roles on 2026-12-09; 26 intern/early-career titles |
| Mastercard | finance | workday | mastercard:wd1:CorporateCareers | yes | 481 open roles on 2026-12-09 |
| Point72 | finance | greenhouse | point72 | yes | 200 open roles on 2026-12-09; 20 intern/early-career titles |
| Truist | finance | workday | truist:wd1:Careers | yes | Atlanta-area employer; 1188+ open roles on 2026-12-09 |
| Virtu Financial | finance | greenhouse | virtu | yes | 43 open roles on 2026-12-09; 11 intern/early-career titles |
| Wells Fargo | finance | workday | wf:wd1:WellsFargoJobs | yes | 1471+ open roles on 2026-12-09 |
| Affirm | fintech | greenhouse | affirm | yes | 223 open roles on 2026-12-09; 8 intern/early-career titles |
| Betterment | fintech | greenhouse | betterment | yes | 19 open roles on 2026-12-09 |
| Block | fintech | greenhouse | block | yes | 180 open roles on 2026-12-09; 2 intern/early-career titles |
| Brex | fintech | greenhouse | brex | yes | 268 open roles on 2026-12-09; 2 intern/early-career titles |
| Carta | fintech | greenhouse | carta | yes | 69 open roles on 2026-12-09; 2 intern/early-career titles |
| Chime | fintech | greenhouse | chime | yes | 76 open roles on 2026-12-09 |
| Coinbase | fintech | greenhouse | coinbase | yes | 253 open roles on 2026-12-09; 21 intern/early-career titles |
| Greenlight Financial Technology | fintech | lever | greenlight | yes | Atlanta-area employer; 11 open roles on 2026-12-09 |
| Mercury | fintech | greenhouse | mercury | yes | 64 open roles on 2026-12-09; 1 intern/early-career titles |
| Plaid | fintech | ashby | plaid | yes | 138 open roles on 2026-12-09 |
| Ripple | fintech | greenhouse | ripple | yes | 98 open roles on 2026-12-09 |
| Robinhood | fintech | greenhouse | robinhood | yes | 185 open roles on 2026-12-09; 21 intern/early-career titles |
| SoFi | fintech | greenhouse | sofi | yes | 60 open roles on 2026-12-09 |
| Stripe | fintech | greenhouse | stripe | yes | 738 open roles on 2026-12-09; 31 intern/early-career titles |
| Upstart | fintech | greenhouse | upstart | yes | 75 open roles on 2026-12-09; 1 intern/early-career titles |
| Wealthfront | fintech | lever | wealthfront | yes | 16 open roles on 2026-12-09 |
| Abridge | healthcare | ashby | abridge | yes | 33 open roles on 2026-12-09 |
| Aledade | healthcare | lever | aledade | yes | 52 open roles on 2026-12-09 |
| Ambience Healthcare | healthcare | ashby | ambiencehealthcare | yes | 17 open roles on 2026-12-09 |
| Flatiron Health | healthcare | greenhouse | flatironhealth | yes | 27 open roles on 2026-12-09 |
| Headway | healthcare | ashby | headway | yes | 77 open roles on 2026-12-09 |
| Included Health | healthcare | lever | includedhealth | yes | 30 open roles on 2026-12-09 |
| Komodo Health | healthcare | greenhouse | komodohealth | yes | 18 open roles on 2026-12-09 |
| Lyra Health | healthcare | lever | lyrahealth | yes | 398 open roles on 2026-12-09 |
| Maven Clinic | healthcare | greenhouse | mavenclinic | yes | 33 open roles on 2026-12-09 |
| Merck | healthcare | workday | msd:wd5:SearchJobs | yes | 773 open roles on 2026-12-09 |
| Omada Health | healthcare | greenhouse | omadahealth | yes | 29 open roles on 2026-12-09 |
| Oscar Health | healthcare | greenhouse | oscar | yes | 164 open roles on 2026-12-09; 2 intern/early-career titles |
| Pfizer | healthcare | workday | pfizer:wd1:PfizerCareers | yes | 615 open roles on 2026-12-09 |
| Ro | healthcare | lever | ro | yes | 54 open roles on 2026-12-09 |
| Tebra | healthcare | greenhouse | tebra | yes | 15 open roles on 2026-12-09 |
| Zocdoc | healthcare | greenhouse | zocdoc | yes | 62 open roles on 2026-12-09 |
| 3M | industrial | workday | 3m:wd1:Search | yes | 772 open roles on 2026-12-09 |
| Agility Robotics | industrial | greenhouse | agilityrobotics | yes | 59 open roles on 2026-12-09 |
| Apptronik | industrial | greenhouse | apptronik | yes | 77 open roles on 2026-12-09 |
| Caterpillar | industrial | workday | cat:wd5:CaterpillarCareers | yes | 842 open roles on 2026-12-09 |
| Divergent | industrial | greenhouse | divergent | yes | 144 open roles on 2026-12-09; 6 intern/early-career titles |
| Dow | industrial | workday | dow:wd1:ExternalCareers | yes | 191 open roles on 2026-12-09; 1 intern/early-career titles among the first 20 listed |
| Fictiv | industrial | greenhouse | fictiv | yes | 100 open roles on 2026-12-09 |
| Formlabs | industrial | greenhouse | formlabs | yes | 281 open roles on 2026-12-09; 38 intern/early-career titles |
| Johnson Controls | industrial | workday | jci:wd5:JCI | yes | 2903+ open roles on 2026-12-09 |
| Xometry | industrial | greenhouse | xometry | yes | 253 open roles on 2026-12-09; 8 intern/early-career titles |
| Clover Health | insurance | greenhouse | cloverhealth | yes | 54 open roles on 2026-12-09 |
| Lemonade | insurance | ashby | lemonade | yes | 46 open roles on 2026-12-09 |
| Abbott | medtech | workday | abbott:wd5:abbottcareers | yes | 2000+ open roles on 2026-12-09 |
| Benchling | medtech | ashby | benchling | yes | 58 open roles on 2026-12-09; 1 intern/early-career titles |
| Butterfly Network | medtech | greenhouse | butterflynetwork | yes | 15 open roles on 2026-12-09 |
| Ginkgo Bioworks | medtech | greenhouse | ginkgobioworks | yes | 16 open roles on 2026-12-09; 4 intern/early-career titles |
| Johnson & Johnson | medtech | workday | jj:wd5:JJ | yes | 1554+ open roles on 2026-12-09; 1 intern/early-career titles among the first 20 listed |
| Medtronic | medtech | workday | medtronic:wd1:MedtronicCareers | yes | 754 open roles on 2026-12-09 |
| Natera | medtech | greenhouse | natera | yes | 221 open roles on 2026-12-09 |
| Neuralink | medtech | greenhouse | neuralink | yes | 77 open roles on 2026-12-09; 19 intern/early-career titles |
| Outset Medical | medtech | greenhouse | outsetmedical | yes | 30 open roles on 2026-12-09 |
| Recursion | medtech | greenhouse | recursionpharmaceuticals | yes | 23 open roles on 2026-12-09; 1 intern/early-career titles |
| Stryker | medtech | workday | stryker:wd1:StrykerCareers | yes | 1519+ open roles on 2026-12-09 |
| Twist Bioscience | medtech | greenhouse | twistbioscience | yes | 70 open roles on 2026-12-09 |
| Veracyte | medtech | greenhouse | veracyte | yes | 35 open roles on 2026-12-09 |
| Carvana | retail | greenhouse | carvana | yes | 1510 open roles on 2026-12-09; 21 intern/early-career titles |
| Everlane | retail | greenhouse | everlane | yes | 30 open roles on 2026-12-09 |
| Faire | retail | greenhouse | faire | yes | 76 open roles on 2026-12-09 |
| Gopuff | retail | lever | gopuff | yes | 756 open roles on 2026-12-09; 6 intern/early-career titles |
| Lowe's | retail | workday | lowes:wd5:LWS_External_CS | yes | 12815+ open roles on 2026-12-09 |
| Misfits Market | retail | greenhouse | misfitsmarket | yes | 39 open roles on 2026-12-09 |
| Nike | retail | workday | nike:wd1:nke | yes | 614 open roles on 2026-12-09 |
| Peloton | retail | greenhouse | peloton | yes | 47 open roles on 2026-12-09 |
| Quince | retail | greenhouse | quince | yes | 146 open roles on 2026-12-09; 3 intern/early-career titles |
| Rent the Runway | retail | greenhouse | renttherunway | yes | 23 open roles on 2026-12-09 |
| Sweetgreen | retail | greenhouse | sweetgreen | yes | 63 open roles on 2026-12-09 |
| Target | retail | workday | target:wd5:targetcareers | yes | 2000+ open roles on 2026-12-09 |
| The Home Depot | retail | workday | homedepot:wd5:CareerDepot | yes | Atlanta-area employer; 916 open roles on 2026-12-09 |
| Thrive Market | retail | greenhouse | thrivemarket | yes | 20 open roles on 2026-12-09 |
| Flexport | supply-chain | greenhouse | flexport | yes | 219 open roles on 2026-12-09; 3 intern/early-career titles |
| Samsara | supply-chain | greenhouse | samsara | yes | 313 open roles on 2026-12-09; 15 intern/early-career titles |
| Airbnb | tech | greenhouse | airbnb | yes | 183 open roles on 2026-12-09; 9 intern/early-career titles |
| Anthropic | tech | greenhouse | anthropic | yes | 684 open roles on 2026-12-09 |
| Cadence | tech | workday | cadence:wd1:External_Careers | yes | 720 open roles on 2026-12-09; 1 intern/early-career titles among the first 20 listed |
| Calendly | tech | greenhouse | calendly | yes | Atlanta-area employer; 2 open roles on 2026-12-09 |
| CallRail | tech | greenhouse | callrail | yes | Atlanta-area employer; 15 open roles on 2026-12-09 |
| Cisco | tech | workday | cisco:wd5:Cisco_Careers | yes | 1448+ open roles on 2026-12-09 |
| Cloudflare | tech | greenhouse | cloudflare | yes | 543 open roles on 2026-12-09; 7 intern/early-career titles |
| Databricks | tech | greenhouse | databricks | yes | 821 open roles on 2026-12-09; 18 intern/early-career titles |
| Datadog | tech | greenhouse | datadog | yes | 390 open roles on 2026-12-09; 5 intern/early-career titles |
| Elastic | tech | greenhouse | elastic | yes | 354 open roles on 2026-12-09 |
| FullStory | tech | ashby | fullstory | yes | Atlanta-area employer; 13 open roles on 2026-12-09 |
| GitLab | tech | greenhouse | gitlab | yes | 234 open roles on 2026-12-09 |
| Intel | tech | workday | intel:wd1:External | yes | 898 open roles on 2026-12-09 |
| MongoDB | tech | greenhouse | mongodb | yes | 441 open roles on 2026-12-09; 6 intern/early-career titles |
| Notion | tech | ashby | notion | yes | 171 open roles on 2026-12-09; 8 intern/early-career titles |
| NVIDIA | tech | workday | nvidia:wd5:NVIDIAExternalCareerSite | yes | 2000+ open roles on 2026-12-09; 5 intern/early-career titles among the first 20 listed |
| Okta | tech | greenhouse | okta | yes | 345 open roles on 2026-12-09 |
| OneTrust | tech | greenhouse | onetrust | yes | Atlanta-area employer; 102 open roles on 2026-12-09 |
| Palantir | tech | lever | palantir | yes | 309 open roles on 2026-12-09; 77 intern/early-career titles |
| Reddit | tech | greenhouse | reddit | yes | 173 open roles on 2026-12-09 |
| Roblox | tech | greenhouse | roblox | yes | 260 open roles on 2026-12-09; 6 intern/early-career titles |
| Rubrik | tech | greenhouse | rubrik | yes | 234 open roles on 2026-12-09; 7 intern/early-career titles |
| Salesforce | tech | workday | salesforce:wd12:External_Career_Site | yes | 1492+ open roles on 2026-12-09; 1 intern/early-career titles among the first 20 listed |
| Salesloft | tech | greenhouse | salesloft | yes | Atlanta-area employer; 18 open roles on 2026-12-09 |
| Scale AI | tech | greenhouse | scaleai | yes | 161 open roles on 2026-12-09; 7 intern/early-career titles |
| Toast | tech | greenhouse | toast | yes | 277 open roles on 2026-12-09 |
| Verkada | tech | greenhouse | verkada | yes | 349 open roles on 2026-12-09; 11 intern/early-career titles |
| Waymo | tech | greenhouse | waymo | yes | 331 open roles on 2026-12-09; 48 intern/early-career titles |
| Zscaler | tech | greenhouse | zscaler | yes | 362 open roles on 2026-12-09 |

## Big employers not yet listed (Workday or own careers site)

These hire interns and new grads too, but no board could be confirmed for them, so they are not
in the table above (a guessed Workday tenant or site name answered 404, or the employer runs its
own careers site). Nothing here is imported. To add one, find its careers page, read the
`https://<tenant>.<wdN>.myworkdayjobs.com/<site>` address, and add a row with platform `workday`
and slug `tenant:wdN:site`.

- **NCR Voyix**: Workday tenant or site not confirmed.
- **Honeywell**: Workday tenant or site not confirmed.
- **Lockheed Martin**: Workday tenant or site not confirmed.
- **GE Aerospace**: Workday tenant or site not confirmed.
- **John Deere**: Workday tenant or site not confirmed.
- **Kimberly-Clark**: Workday tenant or site not confirmed.
- **Adobe**: Workday tenant or site not confirmed.
- **Boston Scientific**: Workday tenant or site not confirmed.
- **Becton Dickinson**: Workday tenant or site not confirmed.
- **Walmart**: Workday tenant or site not confirmed.
- **General Motors**: Workday tenant or site not confirmed.
- **Southern Company**: Workday tenant or site not confirmed.
- **Georgia-Pacific**: Workday tenant or site not confirmed.
- **Adtran**: Workday tenant or site not confirmed.
- **Delta Air Lines**: Workday tenant or site not confirmed.
- **Fiserv**: Workday tenant or site not confirmed.
- **Intercontinental Exchange**: Workday tenant or site not confirmed.
- **Genuine Parts**: Workday tenant or site not confirmed.
- **Aflac**: Workday tenant or site not confirmed.
- **Mohawk Industries**: Workday tenant or site not confirmed.
- **Ecolab**: Workday tenant or site not confirmed.
- **Emerson**: Workday tenant or site not confirmed.
- **Eaton**: Workday tenant or site not confirmed.
- **Dell Technologies**: Workday tenant or site not confirmed.
- **Microsoft**: Workday tenant or site not confirmed.
- **Goldman Sachs**: no Greenhouse, Lever, Ashby or Workday board was confirmed (not probed, or none found).
- **JPMorgan Chase**: no Greenhouse, Lever, Ashby or Workday board was confirmed (not probed, or none found).
- **Bank of America**: no Greenhouse, Lever, Ashby or Workday board was confirmed (not probed, or none found).
- **Morgan Stanley**: no Greenhouse, Lever, Ashby or Workday board was confirmed (not probed, or none found).
- **Deloitte**: no Greenhouse, Lever, Ashby or Workday board was confirmed (not probed, or none found).
- **McKinsey & Company**: no Greenhouse, Lever, Ashby or Workday board was confirmed (not probed, or none found).
- **Boston Consulting Group**: no Greenhouse, Lever, Ashby or Workday board was confirmed (not probed, or none found).
- **Bain & Company**: no Greenhouse, Lever, Ashby or Workday board was confirmed (not probed, or none found).
- **EY**: no Greenhouse, Lever, Ashby or Workday board was confirmed (not probed, or none found).
- **PwC**: no Greenhouse, Lever, Ashby or Workday board was confirmed (not probed, or none found).
- **KPMG**: no Greenhouse, Lever, Ashby or Workday board was confirmed (not probed, or none found).
- **Accenture**: no Greenhouse, Lever, Ashby or Workday board was confirmed (not probed, or none found).
- **UPS**: no Greenhouse, Lever, Ashby or Workday board was confirmed (not probed, or none found).
- **Georgia Power**: no Greenhouse, Lever, Ashby or Workday board was confirmed (not probed, or none found).
