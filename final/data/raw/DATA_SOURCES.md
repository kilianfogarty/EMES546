# Where each dataset came from, and how it was checked

1. eurocontrol_fig5_cancellations_by_segment.csv
   Source: EUROCONTROL/CND/STATFOR Doc394 v1.0 (28 June 2010), 'Ash-cloud of April and May 2010: Impact on Air Traffic', Figure 5 (estimated cancelled flights, ESRA08 region, 15-22 April 2010, eight market segments).
   URL: https://www.eurocontrol.int/sites/default/files/article/attachments/201004-ash-impact-on-traffic.pdf
   How: values were read from the table in the PDF and typed into this CSV. Check: daily totals are 8.2, 17.2, 17.2, 19.6, 18.9, 14.6, 6.6, 1.8 thousand and the grand total is 104.0 thousand, as in the report.
2. eurocontrol_fig8_pct_cancelled_esra08.csv
   Source: same report, Figure 8, ESRA08 row (share of expected flights cancelled each day).
3. market_prices_april2010.csv
   Source: daily closing prices from the Perplexity Finance data connector for Deutsche Lufthansa (LHA.DE), Air France-KLM (AF.PA), easyJet (EZJ.L), Ryanair ADR (RYAAY) and the Euro STOXX 50 index (^STOXX50E), 1-30 April 2010.
   How: tickers were looked up, then daily closes were requested for April 2010 and typed into the CSV. Prices appear adjusted for later corporate actions, so the script uses returns. Ryanair's ADR trades in New York hours. IAG was left out because its pre-2011 history is ambiguous.
   Check: compare a few values with Yahoo Finance (same tickers).
4. GVP_Eruption_List_Holocene_20260424.xlsx
   Source: Smithsonian Global Volcanism Program, Volcanoes of the World, confirmed Holocene eruptions, downloaded 24 April 2026 from https://volcano.si.edu/search_eruption.cfm (your own download).
5. Numbers typed into the script (not files)
   IATA Economic Briefing (May 2010), 'The impact of Eyjafjallajokull's volcanic ash plume': USD 1.7 billion revenue loss for scheduled passenger and cargo services, 15-20 April; USD 418 million total impact on 19 April.
   https://www.iata.org/en/iata-repository/publications/economic-reports/impact-of-ash-plume/
   EUROCONTROL news, 17 Nov 2021: a 2010-type event today would cancel up to about 50,000 flights instead of about 104,000.
   https://www.eurocontrol.int/news/11-years-after-eruption-icelandic-volcano-eyjafjallajokull
6. Assumptions (judgment, not data): event severity, low/high loss per flight, modern-factor range, VEI >= 3 threshold. They are all listed in Step 4 of the script.
