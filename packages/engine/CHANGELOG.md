# Changelog

## [0.18.3](https://github.com/gordonkjlee/factcat/compare/v0.18.2...v0.18.3) (2027-01-02)


### Bug Fixes

* **app:** wait for the last change before a report opened again can be used ([#269](https://github.com/gordonkjlee/factcat/issues/269)) ([8a4c93d](https://github.com/gordonkjlee/factcat/commit/8a4c93d122efa49e82906c3a0e105fedaaadbf35))

## [0.18.2](https://github.com/gordonkjlee/factcat/compare/v0.18.1...v0.18.2) (2026-12-31)


### Bug Fixes

* **app:** say what a page reloaded just after a change is waiting for ([#264](https://github.com/gordonkjlee/factcat/issues/264)) ([78006d0](https://github.com/gordonkjlee/factcat/commit/78006d0d7d06c88db66ed0cba0c1d3fc2db030cc))

## [0.18.1](https://github.com/gordonkjlee/factcat/compare/v0.18.0...v0.18.1) (2026-12-30)


### Bug Fixes

* **app:** compare each hour with the same clock hour across a clock change ([#255](https://github.com/gordonkjlee/factcat/issues/255)) ([6c24035](https://github.com/gordonkjlee/factcat/commit/6c2403548acec7321cba4e71eb6f969697c82c2a))
* **app:** keep a blank name blank when Setup is opened, and ask the timezone only when it applies ([#253](https://github.com/gordonkjlee/factcat/issues/253)) ([be39063](https://github.com/gordonkjlee/factcat/commit/be3906341e21e255efdfde4a88cf3d5867a395ca))
* **app:** keep an edit made while a slow Run is on its way ([#252](https://github.com/gordonkjlee/factcat/issues/252)) ([3f0e13a](https://github.com/gordonkjlee/factcat/commit/3f0e13a5bd8f32b57e3bf4d332bc59e61ae5cf87))
* **app:** Save writes the report its own page shows, and keeps newer edits ([#261](https://github.com/gordonkjlee/factcat/issues/261)) ([bb7417b](https://github.com/gordonkjlee/factcat/commit/bb7417b611dafb6ebfaaaaf5f0fe9be4c5aa41e2))
* **app:** show the highlighted row and the chosen option in Windows High Contrast ([#246](https://github.com/gordonkjlee/factcat/issues/246)) ([848f1d9](https://github.com/gordonkjlee/factcat/commit/848f1d9e7e70156d647c38480902ac5bfb00626d))
* run Retention on a table with a column named like one of its own ([#254](https://github.com/gordonkjlee/factcat/issues/254)) ([b0057e2](https://github.com/gordonkjlee/factcat/commit/b0057e2b559bb7fe645e09f1b6aa410b731b58e6))

## [0.18.0](https://github.com/gordonkjlee/factcat/compare/v0.17.0...v0.18.0) (2026-12-29)


### Features

* **app:** drop the 35-day preset from Retention's Period list ([#241](https://github.com/gordonkjlee/factcat/issues/241)) ([1f5c4a9](https://github.com/gordonkjlee/factcat/commit/1f5c4a9e650da5cb70031189fde2a97e28539492))


### Bug Fixes

* **app:** draw charts in the system's colours in Windows High Contrast ([#244](https://github.com/gordonkjlee/factcat/issues/244)) ([163683d](https://github.com/gordonkjlee/factcat/commit/163683d790c2f1547c7d5846df6c56a0ea6785ba))
* **app:** keep the line colours and their marks in Windows High Contrast ([#236](https://github.com/gordonkjlee/factcat/issues/236)) ([56e6bf3](https://github.com/gordonkjlee/factcat/commit/56e6bf300a953a531f452bfe7f6350b917b4ccff))
* **app:** start an hourly range on the hour ([#243](https://github.com/gordonkjlee/factcat/issues/243)) ([0bfdff5](https://github.com/gordonkjlee/factcat/commit/0bfdff5fda17ba22f567c1a7e2c953890f720a1a))
* **engine:** count only real returns in retention on ClickHouse ([#234](https://github.com/gordonkjlee/factcat/issues/234)) ([d0a15b4](https://github.com/gordonkjlee/factcat/commit/d0a15b495abf044b3e71123272accf6bea17741e))
* **engine:** make breakdowns right on ClickHouse ([#245](https://github.com/gordonkjlee/factcat/issues/245)) ([933da44](https://github.com/gordonkjlee/factcat/commit/933da4418bef5e1df54f129aea1cfba0f9c33e99))


### Documentation

* retake the README screenshots and correct the labels the text quotes ([#235](https://github.com/gordonkjlee/factcat/issues/235)) ([21f216b](https://github.com/gordonkjlee/factcat/commit/21f216b010ffb521a495a59e7912c5911703041d))

## [0.17.0](https://github.com/gordonkjlee/factcat/compare/v0.16.0...v0.17.0) (2026-12-29)


### Features

* **app:** type to filter the long dropdowns on Funnel, Retention, Setup and Preferences ([#215](https://github.com/gordonkjlee/factcat/issues/215)) ([76376a0](https://github.com/gordonkjlee/factcat/commit/76376a08bc3f6903cc5879ffe9a6f0b0ca780646))


### Bug Fixes

* **app:** call an unlabelled entity by its id column on every report screen ([#219](https://github.com/gordonkjlee/factcat/issues/219)) ([2fcd614](https://github.com/gordonkjlee/factcat/commit/2fcd614b5f2644644184e5c9e8e66c7a3e5943e1))
* **app:** keep a change made just before a reload ([#228](https://github.com/gordonkjlee/factcat/issues/228)) ([39b1d18](https://github.com/gordonkjlee/factcat/commit/39b1d186739738e12357122985c11b01ef5595a7))
* **app:** keep a change on Setup or Preferences when the page is reloaded at once ([#231](https://github.com/gordonkjlee/factcat/issues/231)) ([c9568e7](https://github.com/gordonkjlee/factcat/commit/c9568e777963b3ed54e6a3593b088d27fad54cb8))
* **app:** keep the colour picker's focus ring clear of its neighbours ([#214](https://github.com/gordonkjlee/factcat/issues/214)) ([03889fc](https://github.com/gordonkjlee/factcat/commit/03889fc0ce978a1b9acdf573483d473f862b7d42))
* **app:** keep the colour picker's focus ring off the colour it surrounds ([#221](https://github.com/gordonkjlee/factcat/issues/221)) ([2f4dc06](https://github.com/gordonkjlee/factcat/commit/2f4dc06ffc0a5c0108e7b45da8b00d95f0bf712c))
* **app:** keep the highlighted name when event names arrive in an open list ([#227](https://github.com/gordonkjlee/factcat/issues/227)) ([7c9e6da](https://github.com/gordonkjlee/factcat/commit/7c9e6da0cab4a82fef2bb065e2308794bd0a0997))
* **app:** let a group column called fc_roll sit under an Active users overlay ([#220](https://github.com/gordonkjlee/factcat/issues/220)) ([cc5d79e](https://github.com/gordonkjlee/factcat/commit/cc5d79eac8e9ec08c231c00b3d8f0efee4a5d9b1))
* **app:** make the line colours in the format menu 24px targets ([#229](https://github.com/gordonkjlee/factcat/issues/229)) ([163ce2d](https://github.com/gordonkjlee/factcat/commit/163ce2ddef27b5c3b0fc721dc010501410627e7e))
* **app:** name every partial period the same way in an exported chart's footnotes ([#218](https://github.com/gordonkjlee/factcat/issues/218)) ([73301ea](https://github.com/gordonkjlee/factcat/commit/73301ea54310c0886e63875562388960eca8d6fb))
* **app:** show "Run over the limit" only once the estimate is over the limit ([#212](https://github.com/gordonkjlee/factcat/issues/212)) ([341f66a](https://github.com/gordonkjlee/factcat/commit/341f66a45c1db9fedd1dcb45a0d3f2e87acc9309))
* **app:** start a new search on any first edit after a pick, not only a typed key ([#217](https://github.com/gordonkjlee/factcat/issues/217)) ([9be64e3](https://github.com/gordonkjlee/factcat/commit/9be64e3ef9b3d226a74519bc99bb5a96f98ddd63))


### Documentation

* bill every 30 days in the retention example, with the grace in the predicate ([#216](https://github.com/gordonkjlee/factcat/issues/216)) ([19a746c](https://github.com/gordonkjlee/factcat/commit/19a746c76160b5466baf9963daa05e8dbb755979))

## [0.16.0](https://github.com/gordonkjlee/factcat/compare/v0.15.0...v0.16.0) (2026-12-23)


### Features

* **app:** keep each line's colour by name within a report, and let a colour be picked ([#210](https://github.com/gordonkjlee/factcat/issues/210)) ([55817ac](https://github.com/gordonkjlee/factcat/commit/55817acbac87236629d66181cc0b6fc49baa6158))
* **app:** let the Events chart's y axis be log or a log that keeps zero ([#189](https://github.com/gordonkjlee/factcat/issues/189)) ([7c47592](https://github.com/gordonkjlee/factcat/commit/7c475920818d007e689c7483092b1b90dc0c017f))
* **app:** show, place and order the Events chart's legend ([#205](https://github.com/gordonkjlee/factcat/issues/205)) ([080336b](https://github.com/gordonkjlee/factcat/commit/080336bb4aeff59c1c7b8caf706762e5708d1483))
* **app:** type to filter the long dropdowns on Events ([#209](https://github.com/gordonkjlee/factcat/issues/209)) ([d14104e](https://github.com/gordonkjlee/factcat/commit/d14104e3de013b05618a55747ce2471b649909c4))


### Bug Fixes

* **app:** decide Funnel's "may still convert" from the window the query uses ([#193](https://github.com/gordonkjlee/factcat/issues/193)) ([d4389cd](https://github.com/gordonkjlee/factcat/commit/d4389cd894af8e383e2dcfaf4576aa2bc213170c))
* **app:** give Snowflake columns their filters, and filter a non-event timestamp in UTC on both warehouses ([#201](https://github.com/gordonkjlee/factcat/issues/201)) ([a82862d](https://github.com/gordonkjlee/factcat/commit/a82862d3e41dde0d2fd771e958358920c82ee45b))
* **app:** keep the query panel's buttons out of its resize separator, so screen readers reach them ([#211](https://github.com/gordonkjlee/factcat/issues/211)) ([a7c6a0d](https://github.com/gordonkjlee/factcat/commit/a7c6a0d7fb0eb890f1e2f5210d455a6721672470))
* **app:** mark a week or month the range cuts short as partial, and name its days ([#207](https://github.com/gordonkjlee/factcat/issues/207)) ([9926937](https://github.com/gordonkjlee/factcat/commit/9926937c589a68a443fe9259864f3e81038b56eb))
* **app:** price a change made just before Run ([#196](https://github.com/gordonkjlee/factcat/issues/196)) ([c552511](https://github.com/gordonkjlee/factcat/commit/c55251139f646170d43fbf0137c02a2087a5add8))
* **app:** refuse a chart before Run touches the index ([#192](https://github.com/gordonkjlee/factcat/issues/192)) ([be3dbd0](https://github.com/gordonkjlee/factcat/commit/be3dbd027bbc5f72441dcef5175a41887057db02))
* **app:** save Setup's picker lists one list at a time ([#195](https://github.com/gordonkjlee/factcat/issues/195)) ([27f8b9d](https://github.com/gordonkjlee/factcat/commit/27f8b9d0038769e05e464972e124aab640f1c9d3))
* **app:** say what Retention, Events and Reports mean in plain, whole sentences ([#191](https://github.com/gordonkjlee/factcat/issues/191)) ([91ad1fa](https://github.com/gordonkjlee/factcat/commit/91ad1fa6c6cee4b76af6183fb995c0af70f499e5))
* **app:** say what Setup, Preferences, Funnel and run messages mean in plain, whole sentences ([#208](https://github.com/gordonkjlee/factcat/issues/208)) ([996e5c6](https://github.com/gordonkjlee/factcat/commit/996e5c6f59f9b15f0a56561dc37b320feeecf99f))
* **app:** sit the Preferences costume cats in the same cream disc as every other cat ([#204](https://github.com/gordonkjlee/factcat/issues/204)) ([7a0e8b7](https://github.com/gordonkjlee/factcat/commit/7a0e8b7445014be03b02ce27848afcff96e11dcd))
* **dialects:** compare event-time filters and range edges at the right instant on Snowflake, and on BigQuery DATETIME ([#198](https://github.com/gordonkjlee/factcat/issues/198)) ([c86b7d3](https://github.com/gordonkjlee/factcat/commit/c86b7d35a1ba48630a02732afce6b567251da2d6))
* **dialects:** keep a Snowflake event time an instant, so reports count in the reporting zone ([#206](https://github.com/gordonkjlee/factcat/issues/206)) ([06b0648](https://github.com/gordonkjlee/factcat/commit/06b064841cfefd1eac93b627701721096d227720))
* **dialects:** read a DATE or wall-clock entry time as UTC on Snowflake, as on BigQuery ([#203](https://github.com/gordonkjlee/factcat/issues/203)) ([230f94b](https://github.com/gordonkjlee/factcat/commit/230f94bf0e3ba76a4edfdc895868f9f4dc5983ca))
* **dialects:** refuse an unconverted zone in the fallback period start, and honour Sunday weeks ([#194](https://github.com/gordonkjlee/factcat/issues/194)) ([ea63199](https://github.com/gordonkjlee/factcat/commit/ea63199fcd5f3570053d5268a9db9d0d5892f8eb))
* **engine:** read a managed table's size on Snowflake ([#199](https://github.com/gordonkjlee/factcat/issues/199)) ([b42c9f8](https://github.com/gordonkjlee/factcat/commit/b42c9f8c632d8f49f99deb8f9669485335946bc5))
* **engine:** read Snowflake's automatic clustering, and say a live tier tests Snowflake ([#200](https://github.com/gordonkjlee/factcat/issues/200)) ([1333cb8](https://github.com/gordonkjlee/factcat/commit/1333cb8f2d6fab3ed8466efbe823e30820e4c000))

## [0.15.0](https://github.com/gordonkjlee/factcat/compare/v0.14.0...v0.15.0) (2026-12-22)


### Features

* **app:** format the Events chart's axis apart from its values ([#187](https://github.com/gordonkjlee/factcat/issues/187)) ([89de415](https://github.com/gordonkjlee/factcat/commit/89de415605ab7d656f9c549799134a74259f5f15))

## [0.14.0](https://github.com/gordonkjlee/factcat/compare/v0.13.1...v0.14.0) (2026-12-22)


### Features

* **app:** let the query panel sit on the right, and resize it from the keyboard ([#183](https://github.com/gordonkjlee/factcat/issues/183)) ([4539da3](https://github.com/gordonkjlee/factcat/commit/4539da385c14ae25522f6a4f5c047c46ebb2d0e9))
* **app:** show the cat in a cream disc on either theme, on an empty Reports list, and on the PyPI page ([#185](https://github.com/gordonkjlee/factcat/issues/185)) ([b9e530c](https://github.com/gordonkjlee/factcat/commit/b9e530c3dc85171909dafd64e5261bc994d2f39d))


### Bug Fixes

* **app:** say which filters prune for date-expression cluster keys, a partition on the entity, and paused Snowflake clustering ([#182](https://github.com/gordonkjlee/factcat/issues/182)) ([a151931](https://github.com/gordonkjlee/factcat/commit/a15193193eaa6f195d3b4477452e2817459cfc32))


### Documentation

* show Events, Funnel and Retention in the README and on the site, with a command that retakes them ([#180](https://github.com/gordonkjlee/factcat/issues/180)) ([21682c1](https://github.com/gordonkjlee/factcat/commit/21682c16181d63b57ed6046daecbd2005adc6b6f))

## [0.13.1](https://github.com/gordonkjlee/factcat/compare/v0.13.0...v0.13.1) (2026-12-21)


### Bug Fixes

* **app:** keep other edits while a Funnel or Retention number field is half-typed ([#178](https://github.com/gordonkjlee/factcat/issues/178)) ([62f8450](https://github.com/gordonkjlee/factcat/commit/62f8450085b9b0dffcba56eea5719f7b14e1a089))

## [0.13.0](https://github.com/gordonkjlee/factcat/compare/v0.12.0...v0.13.0) (2026-12-19)


### Features

* **app:** explain the Events breakdown controls and say what a chart counted ([#168](https://github.com/gordonkjlee/factcat/issues/168)) ([d1f8acb](https://github.com/gordonkjlee/factcat/commit/d1f8acbd2ee76f21e76b19645b10bcabc27d0f44))
* **app:** put Funnel and Retention on the Events layout ([#169](https://github.com/gordonkjlee/factcat/issues/169)) ([f68d130](https://github.com/gordonkjlee/factcat/commit/f68d13066c3de8d5843bf9ac6a1ca0ee6423fe33))
* **app:** save Funnel and Retention reports, with an editable chart title ([#171](https://github.com/gordonkjlee/factcat/issues/171)) ([4083b24](https://github.com/gordonkjlee/factcat/commit/4083b24faa64bfbb63965623c7a66add12d1080e))
* **app:** tag each saved report with its type ([#174](https://github.com/gordonkjlee/factcat/issues/174)) ([2a8ead3](https://github.com/gordonkjlee/factcat/commit/2a8ead3ea680cc68a857688f7635d4e06ba93a01))


### Bug Fixes

* **app:** keep dropdowns inside the query panel and line up the toolbar ([#173](https://github.com/gordonkjlee/factcat/issues/173)) ([7094f09](https://github.com/gordonkjlee/factcat/commit/7094f09456c309dc3c55adba3ec07d9deec7b05f))
* **app:** keep Events' layout under a denied login, share retyped filters, and read the rail in dark ([#175](https://github.com/gordonkjlee/factcat/issues/175)) ([0eae83a](https://github.com/gordonkjlee/factcat/commit/0eae83a1a14940b038b9568b5287d732813cf2a8))
* **app:** spell date-part filters so BigQuery and Snowflake accept them ([#165](https://github.com/gordonkjlee/factcat/issues/165)) ([d4d0fe0](https://github.com/gordonkjlee/factcat/commit/d4d0fe0a89dc4c2d19500c2bb1b02bec610d16c7))

## [0.12.0](https://github.com/gordonkjlee/factcat/compare/v0.11.0...v0.12.0) (2026-12-08)


### Features

* **app:** save the Events chart as a named report and reopen it from a Reports page ([e0cec4c](https://github.com/gordonkjlee/factcat/commit/e0cec4c278d6d6f78c5a758652c231b7b5df25aa))


### Bug Fixes

* **app:** decide a Retention cohort label's year from the server's day ([c825004](https://github.com/gordonkjlee/factcat/commit/c8250041eb0c8b060bfe9bba86a66eee8be43c7e))
* **app:** decide the Funnel caption's year and "may still convert" from the server's day ([c825004](https://github.com/gordonkjlee/factcat/commit/c8250041eb0c8b060bfe9bba86a66eee8be43c7e))
* **app:** keep concurrent saves of the index record and say when a file cannot be written ([#161](https://github.com/gordonkjlee/factcat/issues/161)) ([ec0008a](https://github.com/gordonkjlee/factcat/commit/ec0008a73bc8513e332072df6848dd97d9ecdbdd))
* **app:** keep Events edits as they are made ([e0cec4c](https://github.com/gordonkjlee/factcat/commit/e0cec4c278d6d6f78c5a758652c231b7b5df25aa))
* **app:** leave a custom date alone while it is typed on Events ([#160](https://github.com/gordonkjlee/factcat/issues/160)) ([81b5211](https://github.com/gordonkjlee/factcat/commit/81b52116564e10f621f16d3cbccd74fa9de995e8))
* **app:** let a click change the Events range controls ([#159](https://github.com/gordonkjlee/factcat/issues/159)) ([d67d1ba](https://github.com/gordonkjlee/factcat/commit/d67d1ba6c6489a63daa7732fb69ea5b90198219a))
* **app:** write the mapping file under a lock, by swap, keeping its permissions ([e0cec4c](https://github.com/gordonkjlee/factcat/commit/e0cec4c278d6d6f78c5a758652c231b7b5df25aa))


### Documentation

* describe saved reports ([e0cec4c](https://github.com/gordonkjlee/factcat/commit/e0cec4c278d6d6f78c5a758652c231b7b5df25aa))

## [0.11.0](https://github.com/gordonkjlee/factcat/compare/v0.10.0...v0.11.0) (2026-12-07)


### Features

* **app:** compare the Events chart with an earlier period, on the page ([002e849](https://github.com/gordonkjlee/factcat/commit/002e849af3e5a39c5b7472ff98d3ae496f94d9ca))
* **app:** compare the Events chart with an earlier period, server side ([8462361](https://github.com/gordonkjlee/factcat/commit/84623611db0e71a6e05372c8006898a19418c418))


### Bug Fixes

* **app:** caption an open funnel range with the reporting zone's today ([1ab2ece](https://github.com/gordonkjlee/factcat/commit/1ab2ece63a63c672839e665da40075b6fe58cac0))
* **app:** caption and mark a retention run against the moment it asked ([1ab2ece](https://github.com/gordonkjlee/factcat/commit/1ab2ece63a63c672839e665da40075b6fe58cac0))
* **app:** carry a saved Snowflake role or warehouse over to its listed name ([9e9ba39](https://github.com/gordonkjlee/factcat/commit/9e9ba3972fe78341a0621fd5d8a20d5946aeebd4))
* **app:** keep a truncated weekday or hour-of-day chart in axis order ([#144](https://github.com/gordonkjlee/factcat/issues/144)) ([c5026b4](https://github.com/gordonkjlee/factcat/commit/c5026b43be1e4c84a1b6f254029b97e61abf4374))
* **app:** keep an Active users line whose period ends on a day with no rows ([4b75770](https://github.com/gordonkjlee/factcat/commit/4b75770205f010d7c1aa5fec264caaabc12477e0))
* **app:** list and save a case-sensitive Snowflake role or warehouse in quotes ([9e9ba39](https://github.com/gordonkjlee/factcat/commit/9e9ba3972fe78341a0621fd5d8a20d5946aeebd4))
* **app:** name the entity's own label in the Active users grain refusal and note ([4b75770](https://github.com/gordonkjlee/factcat/commit/4b75770205f010d7c1aa5fec264caaabc12477e0))
* **app:** read a refused BigQuery job from the client's own error ([9e9ba39](https://github.com/gordonkjlee/factcat/commit/9e9ba3972fe78341a0621fd5d8a20d5946aeebd4))
* **app:** say the current period shows today's value only when the range reaches today ([4b75770](https://github.com/gordonkjlee/factcat/commit/4b75770205f010d7c1aa5fec264caaabc12477e0))
* **app:** store a refreshed picker list while the saved mapping is refused ([9e9ba39](https://github.com/gordonkjlee/factcat/commit/9e9ba3972fe78341a0621fd5d8a20d5946aeebd4))
* **app:** style the job-access refusal as its design showed it ([9e9ba39](https://github.com/gordonkjlee/factcat/commit/9e9ba3972fe78341a0621fd5d8a20d5946aeebd4))
* **dialects:** keep the zone in retention's elapsed clock on Postgres ([c0052a6](https://github.com/gordonkjlee/factcat/commit/c0052a6abd7c330667b457304783af217189fcdd))
* **dialects:** write a shifted period start so DuckDB, Postgres and Trino can parse it ([c0052a6](https://github.com/gordonkjlee/factcat/commit/c0052a6abd7c330667b457304783af217189fcdd))


### Documentation

* describe Compare on the Events chart ([002e849](https://github.com/gordonkjlee/factcat/commit/002e849af3e5a39c5b7472ff98d3ae496f94d9ca))
* **engine:** say that where must reach back window_days - 1 days before report_from ([4b75770](https://github.com/gordonkjlee/factcat/commit/4b75770205f010d7c1aa5fec264caaabc12477e0))

## [0.10.0](https://github.com/gordonkjlee/factcat/compare/v0.9.0...v0.10.0) (2026-12-06)


### Features

* **app:** show rows per charted event per period under the Events chart ([#142](https://github.com/gordonkjlee/factcat/issues/142)) ([08b20f1](https://github.com/gordonkjlee/factcat/commit/08b20f1345903163f1959bc4afc229d7da1c1d24))


### Bug Fixes

* **app:** keep a period with no rows on the Events chart ([#140](https://github.com/gordonkjlee/factcat/issues/140)) ([1c5f979](https://github.com/gordonkjlee/factcat/commit/1c5f979ef9d29e9cc5c7116d0b66d212aec920be))
* **app:** keep overlay series in card order and reload saved cards as saved ([#139](https://github.com/gordonkjlee/factcat/issues/139)) ([c74376c](https://github.com/gordonkjlee/factcat/commit/c74376ccdffe6cc97a3065f10e17196f726aef2d))

## [0.9.0](https://github.com/gordonkjlee/factcat/compare/v0.8.0...v0.9.0) (2026-11-30)


### Features

* **app:** Retention screen ([#135](https://github.com/gordonkjlee/factcat/issues/135)) ([8242839](https://github.com/gordonkjlee/factcat/commit/8242839e404d45cee1300409bbb8cbcd4fb72aa0))
* **engine:** retention entry_where, cohort_where and on_or_after; result rows gain cohort_first_at and cohort_last_at ([ba04d07](https://github.com/gordonkjlee/factcat/commit/ba04d077937befb524ab36a4e824bdd087c6f5d0))


### Bug Fixes

* **engine:** keep a maintainer's note out of the generated retention SQL ([#136](https://github.com/gordonkjlee/factcat/issues/136)) ([0c013e4](https://github.com/gordonkjlee/factcat/commit/0c013e45e67d816f85be4eff72f18fab289f3e08))
* **engine:** retention periods count elapsed 24-hour days from entry, not calendar days ([ba04d07](https://github.com/gordonkjlee/factcat/commit/ba04d077937befb524ab36a4e824bdd087c6f5d0))

## [0.8.0](https://github.com/gordonkjlee/factcat/compare/v0.7.0...v0.8.0) (2026-11-30)


### Features

* **app:** Active users in the Events measure menu ([#113](https://github.com/gordonkjlee/factcat/issues/113)) ([c2182ef](https://github.com/gordonkjlee/factcat/commit/c2182ef1f02913560e046167947c3a1b30c39880))
* **app:** Funnel screen on Setup's table, entity and timestamp ([3942768](https://github.com/gordonkjlee/factcat/commit/3942768326f72efce99489167beb332a05681bba))
* **engine:** funnel entry_where limits who enters at step 1 ([2b1d50f](https://github.com/gordonkjlee/factcat/commit/2b1d50f178c9ff0e877ccae1a4dc4f01b8f214e2))


### Bug Fixes

* **app:** announce Setup's job-access refusal and turn its spinner only while the check runs ([#125](https://github.com/gordonkjlee/factcat/issues/125)) ([b67d4f2](https://github.com/gordonkjlee/factcat/commit/b67d4f23ec550f158075c403dcdd0ee8dd20dbc5))
* **app:** caption the Funnel range with the days the server bounds ([#132](https://github.com/gordonkjlee/factcat/issues/132)) ([9d663b2](https://github.com/gordonkjlee/factcat/commit/9d663b24b190dd643545eaa0ef885c834ade7292))
* **app:** clear a catalogue ring when its step is reset mid-load ([#126](https://github.com/gordonkjlee/factcat/issues/126)) ([67c68c2](https://github.com/gordonkjlee/factcat/commit/67c68c2663863ceda5fee5a7fbf37529ccfa84f3))
* **app:** judge a Setup save by the mapping it will write ([#115](https://github.com/gordonkjlee/factcat/issues/115)) ([d154ae0](https://github.com/gordonkjlee/factcat/commit/d154ae0b4e3fac10637dad088cc28df2096410c2))
* **app:** keep the run's note when an estimate for the same query lands after it ([#131](https://github.com/gordonkjlee/factcat/issues/131)) ([f655483](https://github.com/gordonkjlee/factcat/commit/f65548324046a54dfc3f53ea8ae724abe810cbc8))
* **engine:** funnel within_days counted calendar-day boundaries; it now counts elapsed 24-hour spans ([2b1d50f](https://github.com/gordonkjlee/factcat/commit/2b1d50f178c9ff0e877ccae1a4dc4f01b8f214e2))
* **engine:** rows with a NULL entity or event time no longer enter a funnel ([3942768](https://github.com/gordonkjlee/factcat/commit/3942768326f72efce99489167beb332a05681bba))


### Documentation

* **app:** say in both Setup guides that Setup checks job rights before saving ([#117](https://github.com/gordonkjlee/factcat/issues/117)) ([9e3160d](https://github.com/gordonkjlee/factcat/commit/9e3160d9778634ee16b013ca2aed8cac64048324))

## [0.7.0](https://github.com/gordonkjlee/factcat/compare/v0.6.1...v0.7.0) (2026-11-19)


### Features

* **engine:** rolling active-users measure (library) ([#111](https://github.com/gordonkjlee/factcat/issues/111)) ([193b2eb](https://github.com/gordonkjlee/factcat/commit/193b2eba67d971a1dab29bf8bc5c4bcc711a45aa))


### Bug Fixes

* **app:** refuse a billing project that cannot run jobs in Setup ([#110](https://github.com/gordonkjlee/factcat/issues/110)) ([5fb7c64](https://github.com/gordonkjlee/factcat/commit/5fb7c640e535ec506c4a1045b2550a13a08a3198))

## [0.6.1](https://github.com/gordonkjlee/factcat/compare/v0.6.0...v0.6.1) (2026-10-04)


### Bug Fixes

* **events:** split two event series by one shared group list ([#107](https://github.com/gordonkjlee/factcat/issues/107)) ([f72f36b](https://github.com/gordonkjlee/factcat/commit/f72f36b9a9b9c5b6c15776747db15d1f63beeb92))

## [0.6.0](https://github.com/gordonkjlee/factcat/compare/v0.5.1...v0.6.0) (2026-09-12)


### Features

* **app:** write a rotating factcat.log beside the mapping, and log what the error funnels swallow ([#91](https://github.com/gordonkjlee/factcat/issues/91)) ([ecb07af](https://github.com/gordonkjlee/factcat/commit/ecb07afe27b11eb44a4309861f915c69c1eae5d5))


### Bug Fixes

* **app:** never guess the Unix-epoch unit on the compile path, and persist nothing on failure ([#84](https://github.com/gordonkjlee/factcat/issues/84)) ([d6eb243](https://github.com/gordonkjlee/factcat/commit/d6eb243e2e4bc3fe34b7d5f4cc63e1270563a3c3)), closes [#81](https://github.com/gordonkjlee/factcat/issues/81)
* **engine:** cap Snowflake statements with STATEMENT_TIMEOUT_IN_SECONDS, and say what the guide cannot cap ([#89](https://github.com/gordonkjlee/factcat/issues/89)) ([1d3040d](https://github.com/gordonkjlee/factcat/commit/1d3040d3a10ddef0eb171db7dc3f4f8992ae49ae))
* **tests:** isolate the mapping file from every test, and name the mapping a build serves ([#80](https://github.com/gordonkjlee/factcat/issues/80)) ([1f6af68](https://github.com/gordonkjlee/factcat/commit/1f6af68a45df35613bc3739b572cb41d095a9892))


### Documentation

* make the public surfaces agree — status and versioning, PyPI page, changelog pointer, classifiers ([#90](https://github.com/gordonkjlee/factcat/issues/90)) ([4b81c15](https://github.com/gordonkjlee/factcat/commit/4b81c1566458e8693a38345962aaa0ad474b0210))

## [0.5.1](https://github.com/gordonkjlee/factcat/compare/v0.5.0...v0.5.1) (2026-09-04)


### Documentation

* make the onboarding path work, and pick an installer that exists ([#78](https://github.com/gordonkjlee/factcat/issues/78)) ([327aa47](https://github.com/gordonkjlee/factcat/commit/327aa47571d4374487a3c4994969a4b465834832))

## [0.5.0](https://github.com/gordonkjlee/factcat/compare/v0.4.1...v0.5.0) (2026-09-04)


### Features

* **app:** add analyst sql wording and display case ([#46](https://github.com/gordonkjlee/factcat/issues/46)) ([0975791](https://github.com/gordonkjlee/factcat/commit/09757911959a2167e8fa87cbcb6e58c65db09650))
* **app:** add event series with typed filters and overlay ([#33](https://github.com/gordonkjlee/factcat/issues/33)) ([1f641da](https://github.com/gordonkjlee/factcat/commit/1f641da6bd08e9f4d357d7a85186a49231ad4deb))
* **app:** add hour and cyclic events time grains ([#44](https://github.com/gordonkjlee/factcat/issues/44)) ([9e069df](https://github.com/gordonkjlee/factcat/commit/9e069df847eca6b3a566554b80c781af92535770))
* **app:** add property measures, last-run results, and safer events SQL ([#27](https://github.com/gordonkjlee/factcat/issues/27)) ([88395b6](https://github.com/gordonkjlee/factcat/commit/88395b66382e77267ac757504602c499a721afa1))
* **app:** add Setup layout hints for partition and clustering ([#66](https://github.com/gordonkjlee/factcat/issues/66)) ([4b00263](https://github.com/gordonkjlee/factcat/commit/4b00263365f6908d8a3f84ebedb932ad30ae147c))
* **app:** autosave preferences and unify the save toast ([#49](https://github.com/gordonkjlee/factcat/issues/49)) ([79411f6](https://github.com/gordonkjlee/factcat/commit/79411f6aef49e00dc5e2c35058af87930cac5912))
* **app:** collapsible panes and draggable dividers on events ([#53](https://github.com/gordonkjlee/factcat/issues/53)) ([ed95aaf](https://github.com/gordonkjlee/factcat/commit/ed95aaf36658650c5aca38b9e963a58e4e764a3f))
* **app:** cycle running dots when the cat holds still ([#51](https://github.com/gordonkjlee/factcat/issues/51)) ([1e37839](https://github.com/gordonkjlee/factcat/commit/1e37839725298a19dfa44a3e0b1c6101767fa1ad))
* **app:** every page states its build, and the cap override is offered while estimating ([#70](https://github.com/gordonkjlee/factcat/issues/70)) ([04fe6f6](https://github.com/gordonkjlee/factcat/commit/04fe6f6dc1781be167171ccf6a2c479fbea3e114))
* **app:** Factcat-managed column index — build on Run, refresh, sweep, Setup section ([#68](https://github.com/gordonkjlee/factcat/issues/68)) ([80da3f8](https://github.com/gordonkjlee/factcat/commit/80da3f8f0c51cf32eb90de84bb9c88ed1f375afd))
* **app:** install warehouse extra from Setup ([#31](https://github.com/gordonkjlee/factcat/issues/31)) ([9174e0f](https://github.com/gordonkjlee/factcat/commit/9174e0fa1c41a8aa1dee0577f4b947a73f7235e1))
* **app:** launch the local chart with factcat ([#45](https://github.com/gordonkjlee/factcat/issues/45)) ([ea9acbc](https://github.com/gordonkjlee/factcat/commit/ea9acbc4bd2b15d001f7f9ab80d0eb6723c010bb))
* **app:** list Setup catalog from one step chain ([#32](https://github.com/gordonkjlee/factcat/issues/32)) ([a0245ea](https://github.com/gordonkjlee/factcat/commit/a0245ea3a836475728be3ccb8f2e8dd5608461fb))
* **app:** map chart empty states to mascot poses ([#48](https://github.com/gordonkjlee/factcat/issues/48)) ([80633fb](https://github.com/gordonkjlee/factcat/commit/80633fbd1715ba47532a0550d2627bf8ae420ab3))
* **app:** one download menu per pane with purposeful formats ([#57](https://github.com/gordonkjlee/factcat/issues/57)) ([3f1ed25](https://github.com/gordonkjlee/factcat/commit/3f1ed25a0d1114020c3ed698d4ba1a71d686ade0))
* **app:** override means override, and Run refuses over cap ([#64](https://github.com/gordonkjlee/factcat/issues/64)) ([eea326a](https://github.com/gordonkjlee/factcat/commit/eea326aadf081c691e93b303555b3cd42f6a071b))
* **app:** per-slot breakdown value controls (Value at, If missing, Fill from) ([#63](https://github.com/gordonkjlee/factcat/issues/63)) ([1850bce](https://github.com/gordonkjlee/factcat/commit/1850bce325af6e8beb196fb173fb560d2a7c9f98))
* **app:** persist catalog lists and split event-name refresh ([#47](https://github.com/gordonkjlee/factcat/issues/47)) ([1ee3d77](https://github.com/gordonkjlee/factcat/commit/1ee3d77d2ca151e7e53fe5afdb47eff702bd16c8))
* **app:** prune catalog windows and cache event names ([#43](https://github.com/gordonkjlee/factcat/issues/43)) ([fa9a6f0](https://github.com/gordonkjlee/factcat/commit/fa9a6f04a2b353d4da82f8011a7d175672b68722))
* **app:** sectioned config column and grouped fill-from options ([#65](https://github.com/gordonkjlee/factcat/issues/65)) ([d7fae98](https://github.com/gordonkjlee/factcat/commit/d7fae989c030c06bc7d08d4e9e61677b10c32c36))
* **app:** separate user preferences from project setup ([#36](https://github.com/gordonkjlee/factcat/issues/36)) ([46ac06c](https://github.com/gordonkjlee/factcat/commit/46ac06cc3f1046c9e27524fdc200774252f3ea04))
* **app:** week start and reporting timezone belong to the report builder ([#72](https://github.com/gordonkjlee/factcat/issues/72)) ([97d142e](https://github.com/gordonkjlee/factcat/commit/97d142e672dd18b8a69d9bd7799e058e9c580c1e))
* **app:** width flyout on the panel handle and a labelled row cap ([#55](https://github.com/gordonkjlee/factcat/issues/55)) ([c30e0c2](https://github.com/gordonkjlee/factcat/commit/c30e0c21b0990741858b7a7debb0b00af5a6df84))
* **dialects:** use approx top-K for breakdown labels ([#34](https://github.com/gordonkjlee/factcat/issues/34)) ([5dcb75d](https://github.com/gordonkjlee/factcat/commit/5dcb75d147ed515946153c09ef940c4114332cf9))
* **engine:** add Snowflake adapter and Setup warehouse kind ([#30](https://github.com/gordonkjlee/factcat/issues/30)) ([74bc1cb](https://github.com/gordonkjlee/factcat/commit/74bc1cb78e64fdbf6862cc7f4ae0f5f29f9f88a6))
* **engine:** allow multiple Events breakdowns ([#41](https://github.com/gordonkjlee/factcat/issues/41)) ([37d1120](https://github.com/gordonkjlee/factcat/commit/37d11201b160e6487a6084fecce72965dee21708))
* **engine:** per-column breakdown value semantics (carried, bounds, backfill) ([#62](https://github.com/gordonkjlee/factcat/issues/62)) ([66f9989](https://github.com/gordonkjlee/factcat/commit/66f998919dfc702abd9377aca55131a1259bcf65))
* **engine:** read breakdown values from a caller relation via values_table ([#67](https://github.com/gordonkjlee/factcat/issues/67)) ([f0a922b](https://github.com/gordonkjlee/factcat/commit/f0a922b21f5bc601910ea1a9fe686e102864643a))


### Bug Fixes

* **app:** a named timezone or Unix epoch could not chart at all ([#71](https://github.com/gordonkjlee/factcat/issues/71)) ([772ba75](https://github.com/gordonkjlee/factcat/commit/772ba75cfdc0999c06bb9a4ce4abbe01a1198c14))
* **app:** always show export chrome, never cache HTML ([#59](https://github.com/gordonkjlee/factcat/issues/59)) ([ac75cb0](https://github.com/gordonkjlee/factcat/commit/ac75cb0dd16ed1ff64a0e06cf860fc65770d215d))
* **app:** give every panel a single scroll owner ([#42](https://github.com/gordonkjlee/factcat/issues/42)) ([5ecbf59](https://github.com/gordonkjlee/factcat/commit/5ecbf59b8093901bed0bfed075f5e0763f995c9b))
* **app:** hide refresh while loading and keep spinners turning ([#50](https://github.com/gordonkjlee/factcat/issues/50)) ([cead05d](https://github.com/gordonkjlee/factcat/commit/cead05d4423dc5765e4f1246b79b0305cc7968a6))
* **app:** identical 8px gaps between cards in every collapse state ([#61](https://github.com/gordonkjlee/factcat/issues/61)) ([576e6fe](https://github.com/gordonkjlee/factcat/commit/576e6fedba26f091ff917acb13e1f91cba38cae4))
* **app:** keep chart series colours independent of theme ([#40](https://github.com/gordonkjlee/factcat/issues/40)) ([5974a7f](https://github.com/gordonkjlee/factcat/commit/5974a7f440e52beb83a4e6fd8a581f29030239dd))
* **app:** never queue a run behind the estimate, trim run chrome ([#52](https://github.com/gordonkjlee/factcat/issues/52)) ([af8d497](https://github.com/gordonkjlee/factcat/commit/af8d497cade481c73f8905e0fad769a9a0aa945f))
* **app:** one geometry for every pane-head icon control ([#58](https://github.com/gordonkjlee/factcat/issues/58)) ([5f8e968](https://github.com/gordonkjlee/factcat/commit/5f8e968de09f621b274d368276b63817955c8ad5))
* **app:** page-scroll events with sticky toolbar and slim divider ([#54](https://github.com/gordonkjlee/factcat/issues/54)) ([34ee3a5](https://github.com/gordonkjlee/factcat/commit/34ee3a520307462ec320d762b48d2f183ee166c6))
* **app:** pane popovers no longer ride 6px below their neighbours ([#60](https://github.com/gordonkjlee/factcat/issues/60)) ([ccf9b87](https://github.com/gordonkjlee/factcat/commit/ccf9b87f4882ed3492c5b739bc08d0f9da99584b))
* **app:** Setup no longer points at Preferences for the calendar settings ([#74](https://github.com/gordonkjlee/factcat/issues/74)) ([1464258](https://github.com/gordonkjlee/factcat/commit/14642589cca809ca3be28056a125e41bdb65794e))
* **app:** stop re-querying event names on every events visit ([#56](https://github.com/gordonkjlee/factcat/issues/56)) ([24bee8e](https://github.com/gordonkjlee/factcat/commit/24bee8e539ae3ea20bb1c0ea0e987acf3325f34e))
* **app:** the column index registry lives in .factcat.json, written per column ([#73](https://github.com/gordonkjlee/factcat/issues/73)) ([3f6fe09](https://github.com/gordonkjlee/factcat/commit/3f6fe09d246a8ee4a939166f1d0fd6f2fd07bf70))
* **app:** the sweep no longer destroys the index the chart is asking for ([#75](https://github.com/gordonkjlee/factcat/issues/75)) ([936747a](https://github.com/gordonkjlee/factcat/commit/936747ac463512d2cbd765fcc0fe4eb1159e7037))
* **dialects:** nest Spark explode outside approx_top_k ([#35](https://github.com/gordonkjlee/factcat/issues/35)) ([5891061](https://github.com/gordonkjlee/factcat/commit/5891061ae654782fde91842ab67120b1120a058c))
* **engine:** lower Snowflake result columns, and say the adapter is experimental ([#77](https://github.com/gordonkjlee/factcat/issues/77)) ([7f5315b](https://github.com/gordonkjlee/factcat/commit/7f5315bc4dddcc49b8aebbf02cfb77f6b08d738a))
* **engine:** the (other) fold no longer clashes types on a numeric breakdown ([#69](https://github.com/gordonkjlee/factcat/issues/69)) ([a3e8421](https://github.com/gordonkjlee/factcat/commit/a3e842183e0edb087ec69410edd20169205fb2ec))


### Documentation

* **pitch:** position as an Amplitude and Mixpanel alternative ([#38](https://github.com/gordonkjlee/factcat/issues/38)) ([27a2e02](https://github.com/gordonkjlee/factcat/commit/27a2e0244d5201ad61895a55fe82384b60fd9059))
* **readme:** reframe the problem as modelling decisions ([#39](https://github.com/gordonkjlee/factcat/issues/39)) ([769719c](https://github.com/gordonkjlee/factcat/commit/769719c0f0655e8ca51cba8720cd6c692369af4f))

## [0.4.1](https://github.com/gordonkjlee/factcat/compare/v0.4.0...v0.4.1) (2026-08-29)


### Bug Fixes

* **app:** include Setup guide once in the wheel ([#23](https://github.com/gordonkjlee/factcat/issues/23)) ([a4d6a55](https://github.com/gordonkjlee/factcat/commit/a4d6a55b6183cbfc7ac618c0f2ad8207a3c3f7de))

## [0.4.0](https://github.com/gordonkjlee/factcat/compare/v0.3.0...v0.4.0) (2026-08-29)


### Features

* **app:** add mark, favicon, and colour tokens ([#17](https://github.com/gordonkjlee/factcat/issues/17)) ([927775a](https://github.com/gordonkjlee/factcat/commit/927775a60756c363f638c97af435c53f006a857a))
* **app:** Events workspace with setup catalog and query safety ([#16](https://github.com/gordonkjlee/factcat/issues/16)) ([aba5ab2](https://github.com/gordonkjlee/factcat/commit/aba5ab2b36645d0cbf0e048c7541be5dcf9e83aa))
* **app:** map reporting timezone into Events SQL ([#21](https://github.com/gordonkjlee/factcat/issues/21)) ([9e75bd5](https://github.com/gordonkjlee/factcat/commit/9e75bd5c75f018b7cedf7a7d50d05dbc0ed91263))
* **engine:** add Events breakdowns with top-N and (other) ([#20](https://github.com/gordonkjlee/factcat/issues/20)) ([ee78aba](https://github.com/gordonkjlee/factcat/commit/ee78aba34c3a3d6cff6b039eed8a7581b9346476))

## [0.3.0](https://github.com/gordonkjlee/factcat/compare/v0.2.0...v0.3.0) (2026-08-28)


### Features

* **app:** map tables and columns from BigQuery metadata ([#12](https://github.com/gordonkjlee/factcat/issues/12)) ([4ce3caa](https://github.com/gordonkjlee/factcat/commit/4ce3caa505af8fde3272e50a5b24e7490b47fe41))

## [0.2.0](https://github.com/gordonkjlee/factcat/compare/v0.1.0...v0.2.0) (2026-08-28)


### Features

* **engine:** add Events time series with Total and Uniques ([#6](https://github.com/gordonkjlee/factcat/issues/6)) ([1b97b45](https://github.com/gordonkjlee/factcat/commit/1b97b453627ea9e7cbb74088064ce87713e3b7d3))
* **engine:** add warehouse execute adapters with BigQuery first ([#5](https://github.com/gordonkjlee/factcat/issues/5)) ([c9b2922](https://github.com/gordonkjlee/factcat/commit/c9b292285dd6d5776bd5b7331862f2ded9822a80))

## Changelog
