"""Manual transcriptions of counts and teller names in the linked Commons Journal scans.

The key is volume, zero-based image leaf and the sequential division marker on that leaf.
"""

READINGS = """
84 112 1 205 76|Mr. Dawson;Mr. Perceval|Mr. Charles Pallmer;Mr. Sibthorp
84 112 2 348 160|Mr. Planta;Mr. Dawson|The Marquis of Chandos;Mr. William Duncombe
84 151 1 353 173|Mr. Dawson;Mr. Planta|The Marquis of Chandos;Mr. George Bankes
84 155 1 223 17|Mr. Dawson;Mr. Planta|Mr. Trant;Lord George Lennox
84 160 1 20 220|Lord Viscount Duncannon;Lord George Bentinck|Mr. Planta;Sir George Clerk
84 164 1 207 84|Sir George Clerk|The Marquis of Chandos
84 164 2 115 276|The Marquis of Chandos|Sir George Clerk
84 164 3 99 202|The Marquis of Chandos|Sir George Clerk
84 171 1 158 55|Mr. Planta|Mr. George Bankes
84 171 2 98 218|Mr. George Bankes|Mr. Planta
84 178 1 112 16|Sir George Clerk|Mr. Handcock
84 182 1 233 106|Mr. Planta;Mr. Dawson|Sir Richard Vyvyan;Sir Robert Inglis
84 187 1 320 142|Mr. Dawson;Mr. Planta|The Marquis of Chandos;Mr. Moore
84 187 2 17 233|Mr. Sibthorp;Mr. Trant|Sir George Clerk;Mr. Dawson
84 212 1 26 7|Mr. Twiss|Mr. Robinson
84 230 1 35 5|Mr. Charles Pallmer;Mr. Ross|Mr. Poulett Thomson;Mr. Hume
84 232 1 31 149|Mr. Fyler;Mr. Robinson|Mr. Dawson;Mr. Planta
84 255 1 90 22|Mr. Planta;Sir George Hill|Mr. Fyler;Mr. Robinson
84 267 1 111 197|Mr. Tennyson;Mr. Charles Wood|Mr. Nicolson Calvert;Mr. George Bankes
84 267 2 86 180|Sir John Wrottesley;Lord Viscount Duncannon|Mr. Nicolson Calvert;Mr. Hart Davis
84 292 1 28 73|Mr. Charles Pallmer;Mr. Downie|Mr. Robert Gordon;Mr. Monck
84 293 1 5 33|Mr. Byng;Sir Thomas Fremantle|Mr. Croker;Mr. Frankland Lewis
84 307 1 31 54|Mr. Alderman Wood;Mr. Ward|Mr. Robert Gordon;Mr. Protheroe
71 516 1 28 8|Mr. Rose;The Lord Binning|Mr. Nicolson Calvert;Sir Charles Monck
"""

READINGS += """
84 310 1 39 11|Mr. Slaney|Sir Thomas Baring
84 311 1 8 40|Sir Robert Inglis;Mr. Bransby Cooper|Mr. Warburton;Mr. Hume
84 314 1 190 116|Mr. Solicitor General;Mr. Doherty|Mr. Maurice Fitzgerald;Lord Viscount Duncannon
84 316 1 36 7|Mr. Warburton;Mr. Holmes|Lord Francis Osborne;Lord Viscount Milton
84 316 2 31 7|Mr. Warburton;Mr. Stuart Wortley|Sir Richard Vyvyan;Sir Robert Inglis
84 321 1 12 154|Mr. Hume;Mr. William Marshall|Sir George Hill;Mr. Dawson
84 327 1 61 83|Mr. Hobhouse;Mr. Byng|Mr. Estcourt;Mr. Ross
84 329 1 33 3|The Lord Advocate;Mr. Twiss|Mr. Hume;Mr. Maberly
84 330 1 3 32|Mr. Hume;Mr. Alexander Dawson|Mr. Doherty;Mr. Twiss
84 334 1 118 14|Mr. Planta|Mr. Henry Maxwell
84 342 1 98 60|Sir George Hill|Mr. Charles Grant
84 342 2 61 91|Mr. John Wood|Sir George Hill
84 343 1 27 10|Mr. Kennedy;Mr. Hume|Mr. William Gordon;Mr. Henry Dundas
84 359 1 40 60|Mr. Poulett Thomson;Mr. Hume|Mr. Dawson;Mr. Twiss
84 367 1 40 114|The Marquis of Blandford;Mr. O'Neill|Sir George Clerk;Mr. Dawson
84 367 2 44 135|Mr. Fane;Mr. William Duncombe|Mr. Tennyson;Mr. Nicolson Calvert
84 375 1 18 4|Sir John Nicholl;Mr. Ross|Mr. Hume;Mr. John Wood
84 382 1 - -|Mr. Otway Cave|Mr. Dawson;Sir Alexander Grant
84 392 1 7 46|Mr. Hume;Mr. John Wood|Mr. Twiss;Mr. Ross
"""

DUPLICATE_MARKERS = {(84, 311, 2)}

READINGS += """
71 8 1 23 90|Sir Gilbert Heathcote;Mr. Bennet|Mr. Arbuthnot;Mr. Holmes
71 23 1 25 92|Sir Matthew Ridley;Mr. Robert Gordon|Mr. Robert Ward;Mr. Wood
71 23 2 30 104|Mr. Brougham;Mr. Bennet|Mr. Lushington;Sir George Warrender
71 33 1 44 81|Mr. Grenfell;Mr. Bankes|Mr. Lushington;Mr. Arbuthnot
71 49 1 42 123|General Mathew;Mr. Bennet|Mr. Osborn;Mr. Robert Ward
71 65 1 19 80|Mr. Charles Dundas;Mr. Preston|Mr. Lockhart;Mr. Protheroe
71 67 1 240 77|The Lord Binning;Mr. Robert Ward|Lord Viscount Milton;Mr. Horner
71 167 1 190 122|Mr. Arbuthnot;Mr. Osborn|Mr. Calcraft;Mr. Stuart Wortley
71 172 1 51 218|Mr. Bennet;Mr. Lambton|Mr. Goulburn;Sir George Clerk
71 198 1 82 71|Sir Charles Pole;Mr. Lockhart|Mr. Wrottesley;Mr. Abercromby
71 257 1 56 116|Mr. Grenfell;Lord Viscount Folkestone|Mr. Osborn;Mr. Bagwell
71 266 1 48 140|Mr. Bennet;Sir Matthew White Ridley|Mr. Osborn;Mr. Arbuthnot
71 269 1 100 182|Mr. Williams Wynn;Mr. John Henry Smyth|Mr. William Dundas;Mr. Charles Grant
71 273 1 31 48|Mr. Williams Wynn;The Lord Nugent|Lord Viscount Palmerston;The Lord Binning
71 282 1 40 49|Mr. Calcraft;Sir Matthew White Ridley|Mr. Osborn;Mr. Goulburn
71 309 1 33 108|Mr. Finlay;Mr. Marryat|Sir George Hill;Mr. Arbuthnot
71 310 1 158 102|The Lord Binning;Mr. Osborn|The Lord Nugent;Mr. Macdonald
71 314 1 105 187|Mr. Calcraft;Mr. William Smith|Sir George Hill;Mr. Robert Ward
71 318 1 117 62|The Lord Binning;Mr. Wallace|Mr. Horner;Mr. Bennet
71 325 1 0 89|Sir Francis Burdett;The Lord Cochrane|The Lord Binning;Mr. Wrottesley
71 327 1 47 65|Mr. Williams Wynn;Mr. Serjeant Onslow|Mr. Croker;Mr. Bankes
71 327 2 73 146|Mr. Horner;Mr. Grenfell|Mr. Arbuthnot;Mr. Osborn
71 328 1 31 82|Lord Viscount Folkestone;Mr. Lyttelton|Sir George Hill;Mr. Lushington
71 342 1 88 91|Mr. Marryat;Mr. Manning|Mr. Alexander Baring;Mr. Warre
71 343 1 122 213|Mr. Calcraft;Mr. Williams Wynn|Mr. Long;Mr. Arbuthnot
71 343 2 65 183|Lord Viscount Folkestone;Mr. Robert Gordon|Mr. Charles Grant;Sir George Hill
71 347 1 126 169|Lord Viscount Althorp;Mr. Fremantle|Mr. Robert Ward;Mr. Arbuthnot
71 385 1 148 48|Mr. Arbuthnot;Sir George Hill|Mr. Williams Wynn;Mr. John Peter Grant
71 385 2 124 44|Mr. Arbuthnot;Sir George Hill|Mr. Williams Wynn;Mr. John Peter Grant
71 385 3 32 115|Mr. Calcraft;Sir James Mackintosh|Sir George Hill;Mr. Wetherell
71 385 4 28 111|Mr. Williams Wynn;Mr. Robert Gordon|Mr. Sturges Bourne;Mr. Croker
71 385 5 28 110|Mr. Williams Wynn;Mr. Robert Gordon|Mr. Croker;Mr. Sturges Bourne
71 385 6 29 106|Mr. John Peter Grant;Mr. Williams Wynn|The Lord Binning;Mr. Wood
71 390 1 141 172|Sir Henry Parnell;Mr. Calcraft|Mr. Osborn;Sir George Hill
71 395 1 16 47|Mr. French;Sir John Stewart|Mr. Croker;Sir George Hill
71 400 1 50 46|Lord John Campbell;General Duncan Campbell|Mr. Bootle Wilbraham;Lord Viscount Clive
71 400 2 53 55|General Campbell;Lord John Campbell|Lord Viscount Clive;Mr. Bootle Wilbraham
71 401 1 116 230|Mr. Fremantle;Mr. Macdonald|Mr. Osborn;Mr. Arbuthnot
71 404 1 21 27|Mr. Finlay;Mr. Farquhar|Mr. John Peter Grant;Sir Ronald Ferguson
71 405 1 73 65|Lord John Campbell;Mr. Lambton|Mr. Finlay;Mr. William Smith
71 405 2 83 65|General Duncan Campbell;Mr. Calcraft|Lord Viscount Clive;Mr. Osborn
71 405 3 101 53|Lord John Campbell;Mr. John Smith|Mr. Holme Sumner;Mr. Finlay
71 411 1 16 43|Mr. Hammersley;Mr. John Smith|Mr. Croker;Mr. Arbuthnot
71 412 1 33 76|Lord Viscount Althorp;Mr. Macdonald|Mr. Lushington;Mr. Charles Grant
71 417 1 56 65|Mr. William Smith;Mr. Lockhart|Mr. Wetherell;Mr. Lushington
71 417 2 55 70|Mr. William Smith;Mr. Lockhart|Mr. Lushington;Mr. Wetherell
71 422 1 31 91|Lord Viscount Milton;Mr. Lyttelton|Mr. Charles Grant;Mr. Wetherell
71 422 2 79 29|Mr. Osborn;Mr. Leslie Foster|Mr. Bennet;Mr. Horner
71 438 1 79 19|Sir James Graham;Mr. Swann|Mr. Gore Langton;Mr. Nicolson Calvert
71 442 1 26 60|Mr. Horner;Mr. Bankes|Mr. Attorney General;Mr. William Dundas
71 443 1 50 10|Mr. Horner;Sir James Steuart|Mr. Baring;Sir Frederick Flood
71 448 1 76 29|Mr. Holmes;Mr. Nicolson Calvert|Mr. Holme Sumner;Mr. Alderman Atkins
71 449 1 19 51|Mr. Baring;Sir Samuel Romilly|Mr. Lushington;Mr. Robert Ward
71 456 1 69 68|Mr. Calcraft;Mr. Williams Wynn|Mr. Croker;Sir Joseph Yorke
71 456 2 21 47|Sir Samuel Romilly;Mr. Lyttelton|Mr. Huskisson;Mr. Lushington
71 465 1 55 81|Mr. Williams Wynn;Sir Charles Burrell|Mr. Charles Grant;Mr. Arbuthnot
71 465 2 75 39|Mr. Barry;Mr. Lushington|Mr. Calcraft;Mr. Stuart Wortley
71 471 1 98 100|Mr. Charles Grant;Mr. Lushington|Mr. Calcraft;Mr. Bennet
71 509 1 59 25|Mr. William Dundas;Mr. Robert Ward|Mr. Calcraft;Sir Charles Monck
71 515 1 40 30|Mr. Holme Sumner;Sir James Graham|Mr. Stuart Wortley;Mr. Gore Langton
"""

# Historical precedents printed verbatim as part of an 1816 debate, not contemporary divisions.
QUOTED_MARKERS = {(71, 296, 1), (71, 297, 1)}
DAY_OVERRIDES = {(84, 187, 2): "1829-03-30"}
SUBJECTS = {
    (
        59,
        24,
        1,
    ): "Waterford election petition — request for Mr Pedley to leave the select committee",
    (84, 112, 1): "Roman Catholic disabilities — resume the adjourned debate",
    (
        84,
        112,
        2,
    ): "Roman Catholic disabilities — consider the laws in a committee of the whole House",
    (84, 151, 1): "Roman Catholic Relief Bill — second reading",
    (84, 182, 1): "Roman Catholic Relief Bill — engrossment with amendments",
    (84, 187, 1): "Roman Catholic Relief Bill — third reading",
    (84, 187, 2): "Roman Catholic Relief Bill — proposed additional clause",
    (84, 314, 1): "Daniel O’Connell — qualification to sit for County Clare",
}

READINGS += """
59 24 1 45 54|Mr. Deverell;Mr. Burland|Mr. Attorney General;Mr. William Dundas
71 111 1 241 121|Mr. Robert Ward;Mr. Arbuthnot|Mr. Frankland Lewis;Mr. Fremantle
71 234 1 159 130|Mr. Lushington;Mr. Osborn|Mr. William Smith;Mr. Methuen
71 243 1 77 51|Mr. Mellish;Sir James Graham|Mr. Byng;Mr. Waldegrave
71 253 1 32 16|Mr. Barclay;Mr. Calvert|Sir James Graham;Mr. Swann
71 351 1 32 135|Mr. Horner;Mr. Grenfell|Mr. Osborn;Sir George Hill
71 353 1 98 59|Mr. Robert Ward;Sir James Graham|Mr. Williams Wynn;Mr. John Peter Grant
71 355 1 86 121|Lord Viscount Althorp;Mr. Cartwright|Mr. Lushington;Mr. Charles Grant
71 360 1 141 47|Mr. Osborn;Mr. Wetherell|Lord Archibald Hamilton;Mr. Macdonald
71 368 1 54 112|Lord Viscount Milton;Sir Charles Monck|Lord Viscount Elmley;Sir George Hill
71 368 2 3 82|Sir Egerton Brydges;Mr. Davies Giddy|Mr. Huskisson;The Lord Binning
71 370 1 98 17|Mr. Hart Davis;Mr. Estcourt|Sir John Cox Hippisley;Mr. Casberd
71 374 1 34 93|Sir Charles Monck;Sir Matthew Ridley|Sir Joseph Yorke;Mr. Croker
71 486 1 - -|Mr. Calvert;Mr. Holme Sumner|General Thornton
71 495 1 111 149|Mr. Bankes;Mr. Calcraft|Mr. Lushington;Mr. Barry
71 508 1 28 53|Mr. Stuart Wortley;Lord Viscount Elmley|Mr. Holme Sumner;Sir James Graham
71 508 2 48 31|Mr. Holme Sumner;Sir James Graham|Mr. Calcraft;Mr. Horner
"""

READINGS += """
71 392 1 12 40|Mr. Gipps;Mr. Hall|Mr. Cartwright;Mr. Holme Sumner
71 464 1 82 30|Mr. Holme Sumner;Sir James Graham|Mr. Calcraft;Mr. Gore Langton
"""

# Running headers span two dates, including sittings continued after midnight.
DAY_OVERRIDES.update(
    {
        (71, 23, 1): "1816-02-09",
        (71, 23, 2): "1816-02-09",
        (84, 310, 1): "1829-05-15",
        (84, 311, 1): "1829-05-15",
        (84, 329, 1): "1829-05-21",
        (84, 330, 1): "1829-05-21",
        (84, 342, 1): "1829-05-25",
        (84, 342, 2): "1829-05-25",
        (84, 392, 1): "1829-06-05",
    }
)

DAY_OVERRIDES.update(
    {
        (71, 343, 1): "1816-05-06",
        (71, 343, 2): "1816-05-06",
        (71, 351, 1): "1816-05-08",
        (71, 438, 1): "1816-06-07",
        (71, 456, 1): "1816-06-12",
        (71, 456, 2): "1816-06-12",
    }
)
