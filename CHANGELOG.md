# Changelog

## [1.16.0](https://github.com/eightyeighteyes/aoty-chart-toy/compare/v1.15.0...v1.16.0) (2026-12-23)


### Features

* **api:** a group visit syncs members four at a time (AOTY-174) ([7e86c93](https://github.com/eightyeighteyes/aoty-chart-toy/commit/7e86c93e41ea606d3437626d7b44cfbfdc08d320))
* **api:** a group visit syncs members four at a time (AOTY-174) ([19d6fcb](https://github.com/eightyeighteyes/aoty-chart-toy/commit/19d6fcbabe67eb77839317434d463ee6edeef5a9))
* **api:** groups hold up to 50 members (AOTY-161) ([b09aefc](https://github.com/eightyeighteyes/aoty-chart-toy/commit/b09aefc34a7dd8d589d025f06c47fa17d1306adf))
* **api:** groups hold up to 50 members (AOTY-161) ([25dd4f1](https://github.com/eightyeighteyes/aoty-chart-toy/commit/25dd4f1373be7023f2d4d93c1c62d6ab8054922c))
* **api:** pause_history and the per-user and per-IP history limits (AOTY-163) ([c0c28cb](https://github.com/eightyeighteyes/aoty-chart-toy/commit/c0c28cb0c60551434ac9bfc42d4dd9b1b1aba133))
* **chart:** pending_top waits only on the hot years' tops (AOTY-163) ([7a44a8f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/7a44a8ff76399ca5705f00377db455868714d837))
* **chart:** stop writing the legacy og files (AOTY-173) ([9e595b8](https://github.com/eightyeighteyes/aoty-chart-toy/commit/9e595b89821795bbf8d807993196c6568547e12d))
* **chart:** stop writing the legacy og files (AOTY-173) ([cbd7ed9](https://github.com/eightyeighteyes/aoty-chart-toy/commit/cbd7ed90e885c47a4913e126726907df2e05229a))
* **config:** hot_years and history_years (AOTY-163) ([13f768f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/13f768fc9f8a1f489047521a39def68dceeac7d2))
* **guardrails:** history knobs, limits and mb routing for any-year syncs (AOTY-163) ([a086d9f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a086d9f6c3d300354e0e50833271e04433d5541d))
* **guardrails:** history knobs, read in chunks of ten (AOTY-163) ([a878fbb](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a878fbb3d427e9cf18d0f59f0537847d1f14adb6))
* **infra:** mb reserved concurrency is a variable, prod 4, sandbox 2 (AOTY-154) ([cd5eedd](https://github.com/eightyeighteyes/aoty-chart-toy/commit/cd5eedd4379ed6120b7d308ce6b354aae1767996))
* **infra:** park the mb Lambda's reserved concurrency at 4 in prod (AOTY-154) ([7a8da39](https://github.com/eightyeighteyes/aoty-chart-toy/commit/7a8da39f4f003c86eeb45ae2f244901ec1ab6f49))
* **infra:** the api gets 1024 MB so a visit's threads have CPU (AOTY-174) ([e18b031](https://github.com/eightyeighteyes/aoty-chart-toy/commit/e18b0313c03e51409107463edd2a9f106f834dee))
* **mb:** emit index_only, the answers no live search made (AOTY-163) ([cfbe749](https://github.com/eightyeighteyes/aoty-chart-toy/commit/cfbe7498824e54ab2359f5b3a5d4c09351bea87a))
* **page:** a support kamp link in the credits footer (AOTY-111) ([c28b9d6](https://github.com/eightyeighteyes/aoty-chart-toy/commit/c28b9d6ff7e69e17b22b025371fa910aa6680e6a))
* **page:** a support kamp link in the credits footer (AOTY-111) ([8f8a2b4](https://github.com/eightyeighteyes/aoty-chart-toy/commit/8f8a2b4aa62c195f31c6adfc76a433f1bfa8ac06))
* **sync:** a second FIFO queue for past years, with its own mapping and workers (AOTY-164) ([a04fb1a](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a04fb1af45e82a565c2b2e833c990eb9e975549a))
* **sync:** a second FIFO queue for past years, with its own mapping and workers (AOTY-164) ([a87c349](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a87c349e09f98873aa9224a4791129c8f1e4f677))
* **sync:** a store outside the hot years sends everything to mb-cold (AOTY-163) ([da8e32f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/da8e32fa6babf1cda58dce6320718809a450a5d6))
* **tools:** delete_legacy_charts removes the yearless chart.json files (AOTY-126) ([adeb599](https://github.com/eightyeighteyes/aoty-chart-toy/commit/adeb5998dac0c8bf2c6648cf38290d6e278321a7))
* **tools:** load test history backlogs, probes and a baseline; fake Last.fm history users (AOTY-164) ([90410be](https://github.com/eightyeighteyes/aoty-chart-toy/commit/90410bee76a282b6261f3d957306646c58e97338))
* **tools:** serve_shell previews since-release first-visit panels (AOTY-165) ([c926692](https://github.com/eightyeighteyes/aoty-chart-toy/commit/c92669220ce602a56252b38eb955e9214f29d894))
* **tools:** serve_shell previews since-release first-visit panels (AOTY-165) ([647f53b](https://github.com/eightyeighteyes/aoty-chart-toy/commit/647f53beff6aed5c3744bdf6483042bc75b3c0a6))
* **tools:** serve_shell previews the history refusals (AOTY-163) ([73c947f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/73c947f8134bb256d9648de1f0493cb1e19a6436))
* **tools:** the load test runs 50-member groups and reports what criterion 3 reads (AOTY-161) ([801866a](https://github.com/eightyeighteyes/aoty-chart-toy/commit/801866a995826f06eedd708ce0a89dde667e1059))
* **tools:** the load test times a group visit, survives its timeout and checks the window fills (AOTY-174) ([4a18ff3](https://github.com/eightyeighteyes/aoty-chart-toy/commit/4a18ff3811b6e259b51c54cff47f84f49c9fd41b))
* **web:** say when older years are paused or a user's hour of years is used up (AOTY-163) ([a5bd34e](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a5bd34ee77d44146ead4617427c428efd178ad7b))


### Bug Fixes

* **api:** a since-release window reports its own chart's album totals (AOTY-146) ([4a44931](https://github.com/eightyeighteyes/aoty-chart-toy/commit/4a44931ec2fd01f10912af74ad5510f737626acc))
* **api:** count an unknown registration's history years from 2002, not the window's year (AOTY-163) ([f956cfd](https://github.com/eightyeighteyes/aoty-chart-toy/commit/f956cfd13faebab1ae58477626e9786701015a3e))
* **api:** since-release windows report album totals of their own (AOTY-146) ([3bade7f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/3bade7f297937cdcd2abd2efaeb76e98d3790008))
* **groups:** a finished-error year that is re-syncing reads the same to the api and the builder (AOTY-168) ([9cba31e](https://github.com/eightyeighteyes/aoty-chart-toy/commit/9cba31eb541d7c17f10666208eeaa03c9de5f468))
* **groups:** a group visit skips members by the window's years, as window_state does (AOTY-166) ([cc3cbe3](https://github.com/eightyeighteyes/aoty-chart-toy/commit/cc3cbe3dc8ad2309d78aba3b9973c60ca120788d))
* **groups:** a group visit skips members by the window's years, as window_state does (AOTY-166) ([d605901](https://github.com/eightyeighteyes/aoty-chart-toy/commit/d6059012da845db9e97cb34fa525d79488a82d81))
* **groups:** one loading count and one caller number on a group page (AOTY-160) ([1bf4f50](https://github.com/eightyeighteyes/aoty-chart-toy/commit/1bf4f500ea638e34d07229c3bb4ac8fd5c1f8e66))
* **groups:** one readiness rule for the api and the chart builder (AOTY-160) ([f2e0039](https://github.com/eightyeighteyes/aoty-chart-toy/commit/f2e0039d5a3bfa399354ae143b11cb816e8b9282))
* **groups:** rank a ready member with no store for the window instead of counting them waiting (AOTY-168) ([cfa601d](https://github.com/eightyeighteyes/aoty-chart-toy/commit/cfa601db1ae3d11bae3a9fabb948ea0ff3246b3a))
* **page:** chart grid columns are equal whatever the content (AOTY-162) ([99d5a92](https://github.com/eightyeighteyes/aoty-chart-toy/commit/99d5a92827d767cd4d77a6a6eb50d8fa7caeb538))
* **page:** chart grid columns stay equal width (AOTY-162) ([d6c8973](https://github.com/eightyeighteyes/aoty-chart-toy/commit/d6c8973c5cfbe3fdf78b92344defbf25403318ab))
* **page:** one caller number on the request line, banner and tab title (AOTY-160) ([63c944d](https://github.com/eightyeighteyes/aoty-chart-toy/commit/63c944dc3907e949a1136209baa843654d5d8abf))
* **page:** the group banner and sub line show one loading count (AOTY-160) ([3a09a36](https://github.com/eightyeighteyes/aoty-chart-toy/commit/3a09a36dc9114091fb172b5698772b097a19536c))
* **tools:** the load test tallies its answers without reading a kind before it exists (AOTY-164) ([21906b1](https://github.com/eightyeighteyes/aoty-chart-toy/commit/21906b1af646ecc176a27e85d147fe6c4f144deb))
* **tools:** the load test's group build counts read the right columns (AOTY-175) ([fc8866c](https://github.com/eightyeighteyes/aoty-chart-toy/commit/fc8866cbefde383045f50600de0ff711906d6506))
* **tools:** the load test's group build counts read the right columns (AOTY-175) ([441e9bd](https://github.com/eightyeighteyes/aoty-chart-toy/commit/441e9bdca98b23c1260c75eac1e9573f6b98fdc9))
* **tools:** the load test's yardstick can sit behind the same plain syncs as a history run (AOTY-164) ([93b46e2](https://github.com/eightyeighteyes/aoty-chart-toy/commit/93b46e248b3876984d2db055a4bcd7fe15128cc2))


### Performance Improvements

* **chart:** keep settled albums items across warm runs, evicted by the mb lane's poke (AOTY-169) ([07ab5f9](https://github.com/eightyeighteyes/aoty-chart-toy/commit/07ab5f943d3f6e3509a38ea470c45af7bf9d70ea))
* **chart:** keep settled albums items across warm runs, evicted by the mb lane's poke keys (AOTY-169) ([bf1f6bf](https://github.com/eightyeighteyes/aoty-chart-toy/commit/bf1f6bf313be767fa03b6c84b6c94d39a55a7701))
* **infra:** trim alarms to the free ten (F1), metrics follow the alarm tier, one uptime metric (AOTY-171) ([4e17592](https://github.com/eightyeighteyes/aoty-chart-toy/commit/4e175925ce7402a57905bd59735730f4f3da25b0))
* **infra:** trim alarms to the free ten (F1), metrics follow the alarm tier, one uptime metric (AOTY-171) ([026d150](https://github.com/eightyeighteyes/aoty-chart-toy/commit/026d150f1ec150d24ae35deb79241f91859bafae))
* **metrics:** metrics only where an alarm reads them; an empty mb run writes none (AOTY-170) ([61ae124](https://github.com/eightyeighteyes/aoty-chart-toy/commit/61ae1247e1f49f5df53e4724fe261c2bc12aaea9))
* **metrics:** metrics only where an alarm reads them; an empty mb run writes none (AOTY-170) ([f497274](https://github.com/eightyeighteyes/aoty-chart-toy/commit/f4972740817ee9002f0a44264ef0de77461aff28))

## [1.15.0](https://github.com/eightyeighteyes/aoty-chart-toy/compare/v1.14.0...v1.15.0) (2026-12-22)


### Features

* **page:** say when a refused group visit can start, and ask again once (AOTY-158) ([a3e306c](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a3e306c1751fd3a9337a64e7857cf05c30621c32))
* **page:** years before 2002 open on since release (AOTY-159) ([24c6db6](https://github.com/eightyeighteyes/aoty-chart-toy/commit/24c6db6a1100018c3fd09b46a7b7967a5d95b189))
* **page:** years before 2002 open on since release (AOTY-159) ([dde6a46](https://github.com/eightyeighteyes/aoty-chart-toy/commit/dde6a4669b7e8b62ccf18028fe1a08a01924183a))


### Bug Fixes

* **groups:** a window with members to sync isn't held by the claim spacing (AOTY-158) ([8a002cd](https://github.com/eightyeighteyes/aoty-chart-toy/commit/8a002cd84221c52be22629866008547b6ebcff20))
* **groups:** a window with members to sync isn't stranded by the claim spacing (AOTY-158) ([887e3ba](https://github.com/eightyeighteyes/aoty-chart-toy/commit/887e3bacc2f6d66ea81770a8ee9b14e106da98c9))
* **page:** keep a page's remembered theme while its chart is made (AOTY-157) ([46c3de3](https://github.com/eightyeighteyes/aoty-chart-toy/commit/46c3de3b9482449151e4a144605f77cf606c140a))
* **page:** keep a page's remembered theme while its chart is made (AOTY-157) ([9ecc323](https://github.com/eightyeighteyes/aoty-chart-toy/commit/9ecc3237dd3d3a7c2d58d849c7e02e36f5d2cc93))

## [1.14.0](https://github.com/eightyeighteyes/aoty-chart-toy/compare/v1.13.0...v1.14.0) (2026-12-20)


### Features

* **api:** sync and status per listening year (AOTY-117) ([dff47c3](https://github.com/eightyeighteyes/aoty-chart-toy/commit/dff47c3e22e682343a51eefc66f578044ef921e0))
* **chart:** a user chart for any year and window, at per-year paths (AOTY-119) ([9c97d3a](https://github.com/eightyeighteyes/aoty-chart-toy/commit/9c97d3afe8571da65e22aec070e829affd2c5d60))
* **chart:** chart requests go through a FIFO queue, not async invokes (AOTY-144) ([9629095](https://github.com/eightyeighteyes/aoty-chart-toy/commit/9629095a9af5b371911a8ccf824d413ed220d053))
* **chart:** chart requests go through a FIFO queue, not async invokes (AOTY-144) ([791e1f1](https://github.com/eightyeighteyes/aoty-chart-toy/commit/791e1f15f1ab03c9c12b6f13a502e2e3f755a835))
* **chart:** group charts rebuild when their albums' counts land (AOTY-132) ([c9178d8](https://github.com/eightyeighteyes/aoty-chart-toy/commit/c9178d836f3279fa63bbe7460ae418d13762ff20))
* **chart:** group charts rebuild when their albums' items or track counts land (AOTY-132) ([d630249](https://github.com/eightyeighteyes/aoty-chart-toy/commit/d6302499f3f8a978410ae761aa9cd33209bd2211))
* charts for any year reach sync, the api, the card Lambda and IAM (AOTY-119) ([3055c7d](https://github.com/eightyeighteyes/aoty-chart-toy/commit/3055c7d476d98715042c071ad822ae2f803168b2))
* **chart:** since-release charts in chart_core (AOTY-119) ([2d079d8](https://github.com/eightyeighteyes/aoty-chart-toy/commit/2d079d8159b83c693f1a6f61cb12b8cac1489430))
* group charts for any year and window, with the member filter (AOTY-122) ([8500aea](https://github.com/eightyeighteyes/aoty-chart-toy/commit/8500aeaeea657b79547c2858c976972edc9606f9))
* **groups:** group charts and visit syncs for any year and window (AOTY-122) ([c87ca81](https://github.com/eightyeighteyes/aoty-chart-toy/commit/c87ca819b8d87ec80770f7e61ca81d6e7e7b459a))
* **index:** track counts from the MusicBrainz release dump (AOTY-125) ([8b43965](https://github.com/eightyeighteyes/aoty-chart-toy/commit/8b43965fa34a4ae3dcb1fa086687c39fba2ae709))
* **infra:** a daily task for the release dump's track counts (AOTY-125) ([bcd82cb](https://github.com/eightyeighteyes/aoty-chart-toy/commit/bcd82cbc02b639649eeefc9113b41d6e508a9c29))
* **mb:** past listening years are dated from the release index alone (AOTY-138) ([3d327eb](https://github.com/eightyeighteyes/aoty-chart-toy/commit/3d327ebc750cf75c258383da44384477d1faefb4))
* **mb:** past listening years are dated from the release index alone (AOTY-138) ([d242ca3](https://github.com/eightyeighteyes/aoty-chart-toy/commit/d242ca353ff1493749022b1e134d0f0dd2bfafb8))
* **mb:** past years' track counts are live for the top 150, the release dump's for the rest (AOTY-141) ([fcc9fe0](https://github.com/eightyeighteyes/aoty-chart-toy/commit/fcc9fe0f8d7268fdb14bfe47864a3c99d4b3a64c))
* **mb:** past years' track counts: live for the top 150, the dump for the rest (AOTY-141) ([12601ae](https://github.com/eightyeighteyes/aoty-chart-toy/commit/12601ae937c4d7b581445eeccbbe0e9fe0ee5079))
* **mb:** track counts for hot albums of any year (AOTY-36) ([7b7ad98](https://github.com/eightyeighteyes/aoty-chart-toy/commit/7b7ad982d0bf7470ac131103abac987fe8d9294f))
* **mb:** write release-dump track counts with no MusicBrainz request (AOTY-125) ([b58f333](https://github.com/eightyeighteyes/aoty-chart-toy/commit/b58f333f8dc3a51913723c3aa0979561a7b63eaf))
* **page:** keep polling while a chart's covers are on their way (AOTY-152) ([bbfcadb](https://github.com/eightyeighteyes/aoty-chart-toy/commit/bbfcadb30e872edb563b8ac629fe7bd2b8405103))
* sync any listening year, with per-year status (AOTY-117) ([a39ce13](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a39ce13b28a6e02bd4fd06d1d2c52c47f5a9dd01))
* **sync:** every sync re-sends its year's top albums that need a count (AOTY-36) ([a8eef12](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a8eef1211f2c92fd21c803945500c42793a10074))
* **sync:** per-year row fields and past-year ranges (AOTY-117) ([80a768a](https://github.com/eightyeighteyes/aoty-chart-toy/commit/80a768a84e97cf47bc67703d935e5dd6535351d2))
* **sync:** sync any listening year (AOTY-117) ([0611b4b](https://github.com/eightyeighteyes/aoty-chart-toy/commit/0611b4bb87783cf8cffe72ecff7d42ac3465257f))
* the current year comes from the clock, not TARGET_YEAR (AOTY-116) ([1731e98](https://github.com/eightyeighteyes/aoty-chart-toy/commit/1731e98bfce36c911bfee8a9d2c51715b730ee3c))
* the year comes from the clock, not TARGET_YEAR (AOTY-116) ([a914bb4](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a914bb4f258ca023c85a9a21020e279904f2ee6b))
* **tools:** history cost spike for albums of any year (AOTY-115) ([a1a350e](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a1a350e05aa634e1379ce0c417f9ba4c0d13fe00))
* **tools:** history cost spike for albums of any year (AOTY-115) ([ec03946](https://github.com/eightyeighteyes/aoty-chart-toy/commit/ec03946d897ae01e2a277140b8a5dc82729ac40f))
* **tools:** serve_shell --now previews another day (AOTY-116) ([826ecc9](https://github.com/eightyeighteyes/aoty-chart-toy/commit/826ecc935e56a8ee1092c11cca8afba444cb875d))
* track counts for hot albums of any year (AOTY-36) ([7630210](https://github.com/eightyeighteyes/aoty-chart-toy/commit/763021060607f920e5b37b9bb47d9bb8830d25a0))
* track counts from the MusicBrainz release dump (AOTY-125) ([46b96e5](https://github.com/eightyeighteyes/aoty-chart-toy/commit/46b96e5510f1218d5b38cd49b866c8575264fc58))
* user charts for any year and window, at per-year paths (AOTY-119) ([9794106](https://github.com/eightyeighteyes/aoty-chart-toy/commit/979410663108724861ffdca64188066cbcb8933a))
* **web:** a chart still being checked keeps the page watching (AOTY-133) ([376b6a3](https://github.com/eightyeighteyes/aoty-chart-toy/commit/376b6a3ac5f8531b1e0e62e7ae5e4d71a986e9a1))
* **web:** a chart still being checked keeps the page watching quietly (AOTY-133) ([f138f92](https://github.com/eightyeighteyes/aoty-chart-toy/commit/f138f92cc06a808f61a22c094beab43c1bdda6d9))
* **web:** a chart still checked after 30 minutes offers a finished year instead of going quiet (AOTY-142) ([bc40cac](https://github.com/eightyeighteyes/aoty-chart-toy/commit/bc40cacf9c9845d86ac54b203ea86d4e0693b5bb))
* **web:** a long-checking chart offers a finished year instead of going quiet (AOTY-142) ([cce5117](https://github.com/eightyeighteyes/aoty-chart-toy/commit/cce51171c41147b993eb457464179f8df7bf88db))
* **web:** a year or window change keeps you on the page (AOTY-130) ([492116a](https://github.com/eightyeighteyes/aoty-chart-toy/commit/492116a88bb7f0c014f58d2c2fa3694120a5eb6c))
* **web:** a year or window change keeps you on the page, only the chart changes (AOTY-130) ([124c223](https://github.com/eightyeighteyes/aoty-chart-toy/commit/124c223fb9edb25b351cda353355ca20f30d9872))
* **web:** group pages for any year and window, with the picker (AOTY-122) ([c011c5d](https://github.com/eightyeighteyes/aoty-chart-toy/commit/c011c5dd1c295c1803750e364fbdddee5c37ae69))
* **web:** share links, images and previews carry the year and window (AOTY-121) ([e35c742](https://github.com/eightyeighteyes/aoty-chart-toy/commit/e35c742ae3850b9e5815de990ef3ab46eab6232c))
* **web:** share links, images and previews carry the year and window (AOTY-121) ([38af6b0](https://github.com/eightyeighteyes/aoty-chart-toy/commit/38af6b060503b6575a464f7e72208c4cdf046d2f))
* **web:** the default preview image names no year (AOTY-116) ([28b62b5](https://github.com/eightyeighteyes/aoty-chart-toy/commit/28b62b571abad61b39f3eeac6a93e1a0b89cb88a))
* **web:** the page loads any year and window (AOTY-118) ([f6fdd7e](https://github.com/eightyeighteyes/aoty-chart-toy/commit/f6fdd7ef71d2830faa4acec57d719929a3d5fcf3))
* **web:** the page loads any year and window (AOTY-118) ([30c56a7](https://github.com/eightyeighteyes/aoty-chart-toy/commit/30c56a702857a5ebbe07ca9a5f7ddcf1f854ac59))
* **web:** the page's year is the clock's, and the shell names none (AOTY-116) ([367ab95](https://github.com/eightyeighteyes/aoty-chart-toy/commit/367ab955f96296e72eab9534210caefb843253f8))
* **web:** the year picker and the in/since window switch (AOTY-120) ([6fef477](https://github.com/eightyeighteyes/aoty-chart-toy/commit/6fef477efb14e91886ed1b5d8df739b38b8ace50))
* **web:** the year picker and the in/since window switch (AOTY-120) ([4f272e2](https://github.com/eightyeighteyes/aoty-chart-toy/commit/4f272e2c53b85bbf401ba06f08e5c8be479b5ef1))
* **web:** yearswitch.js, the rules for changing a page's year in place (AOTY-130) ([aba8fc6](https://github.com/eightyeighteyes/aoty-chart-toy/commit/aba8fc6b432be5aa6a40ac5f4cfdd134c648ebd1))


### Bug Fixes

* **api:** POST sync's window status is computed as GET status's (AOTY-147) ([74f3fb5](https://github.com/eightyeighteyes/aoty-chart-toy/commit/74f3fb5ebe6ea08c3004d33c73c70ced53867d81))
* **api:** POST sync's window status matches GET status (AOTY-147) ([82d2016](https://github.com/eightyeighteyes/aoty-chart-toy/commit/82d2016b43be47efb41a122b960869de37ceedac))
* **api:** the group status reads each member's fields for the window's own years (AOTY-137) ([17835b5](https://github.com/eightyeighteyes/aoty-chart-toy/commit/17835b534ac78848f31fbb164ba8a0d40a8328b2))
* **api:** the group status reads the window's own years (AOTY-137) ([714f211](https://github.com/eightyeighteyes/aoty-chart-toy/commit/714f211653b920bbbd82c9b88f164776ee871651))
* **chart:** chart requests Lambda couldn't run go to a queue the builder drains (AOTY-140) ([f82d2ad](https://github.com/eightyeighteyes/aoty-chart-toy/commit/f82d2ad66d8b598bcf511b5ef60f9ac35504faaa))
* **chart:** chart requests Lambda couldn't run go to a queue the builder drains (AOTY-140) ([e02aab6](https://github.com/eightyeighteyes/aoty-chart-toy/commit/e02aab6edc5d5db9c57113a34c37439a139d562f))
* **chart:** count albums waiting on a track count as pending (AOTY-124) ([7233ab2](https://github.com/eightyeighteyes/aoty-chart-toy/commit/7233ab25b47ebdb4138cb36d5619f8e4ace548e2))
* **chart:** rate-limit the pending pass's cold-tail rebuilds (AOTY-139) ([58dec84](https://github.com/eightyeighteyes/aoty-chart-toy/commit/58dec8480020aeeb4ffe12c212350ba5a14a9d3c))
* **chart:** the pending pass rebuilds a chart's cold tail at most every 10-30 minutes (AOTY-139) ([9db06d6](https://github.com/eightyeighteyes/aoty-chart-toy/commit/9db06d659c4641185be1f0572f56766e22dcee40))
* count tracks for every album dated a past year, and wait on them (AOTY-124) ([8246f8d](https://github.com/eightyeighteyes/aoty-chart-toy/commit/8246f8d9db2677708a3b090d782cd3e6eabadabf))
* **groups:** a visit to a new year or window creates its group chart (AOTY-136) ([bab5041](https://github.com/eightyeighteyes/aoty-chart-toy/commit/bab5041106d41b51814d1ea2823b2ce2cc05fdc3))
* **groups:** a visit to a new year or window creates that window's group chart (AOTY-136) ([87004e3](https://github.com/eightyeighteyes/aoty-chart-toy/commit/87004e3d62ed1f68a38b6f628a4ff46a29cb93d3))
* **infra:** the chart queue's mapping sets no maximum_concurrency (AOTY-144) ([970fe34](https://github.com/eightyeighteyes/aoty-chart-toy/commit/970fe34e2b0834748aab1a807787b263f27e7b14))
* **infra:** the chart queue's mapping sets no maximum_concurrency (AOTY-144) ([912f60d](https://github.com/eightyeighteyes/aoty-chart-toy/commit/912f60df03075dfc63b4ed8bf20832e80c96db97))
* **infra:** the index task role may list the store bucket (AOTY-135) ([a45e1c9](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a45e1c992df479eb567a7bdc4be615531e2e0ef6))
* **infra:** the index task role may list the store bucket, so a missing key is a 404 (AOTY-135) ([7e9f6a9](https://github.com/eightyeighteyes/aoty-chart-toy/commit/7e9f6a9658e71309ce7cdc3d7f9846d6c6957c2a))
* **mb:** count tracks for albums dated the year any message names, hot or cold (AOTY-124) ([1bef590](https://github.com/eightyeighteyes/aoty-chart-toy/commit/1bef5906326b4b6c93fccbe6b4f2bdc6db9a1e33))
* **sync:** check a past year's whole store for albums needing a track count (AOTY-124) ([efd541e](https://github.com/eightyeighteyes/aoty-chart-toy/commit/efd541ef3a60a169556d2dcfd54870ae746b2865))
* **tools:** the history spike compares index years as ints, and orders lookups by shard (AOTY-115) ([093c8cf](https://github.com/eightyeighteyes/aoty-chart-toy/commit/093c8cf79a68b31dc960405a746a1ab039737a2a))
* **web:** a chart that's only late never says "couldn't build" (AOTY-143) ([40009bb](https://github.com/eightyeighteyes/aoty-chart-toy/commit/40009bb4a451a6ab1e46cc9bb75721918a23c71b))
* **web:** a chart that's only late says "making your chart", never "couldn't build" (AOTY-143) ([149843e](https://github.com/eightyeighteyes/aoty-chart-toy/commit/149843e756af3a717c8e7c64a08780e98966efd0))


### Performance Improvements

* **chart:** an unchanged settled year rebuilds only the requested chart (AOTY-151) ([b185fc1](https://github.com/eightyeighteyes/aoty-chart-toy/commit/b185fc1565c8a24af78904de26f905101c49c075))
* **chart:** an unchanged settled year rebuilds only the requested chart (AOTY-151) ([1cd4910](https://github.com/eightyeighteyes/aoty-chart-toy/commit/1cd491051302828284cdc71012c52c0aa82d4b12))
* **chart:** fetch only the item fields a build reads; one full vCPU for the builder ([c91864f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/c91864fb62533ac74f374755a821164c0ea2b8d5))
* **chart:** fetch only the item fields a build reads; one full vCPU for the builder ([724b7fb](https://github.com/eightyeighteyes/aoty-chart-toy/commit/724b7fbf711f8e8b74f468c68fa47be4e58d4169))
* **chart:** find pending users through a sparse GSI, not a table Scan (AOTY-127) ([fee377e](https://github.com/eightyeighteyes/aoty-chart-toy/commit/fee377efd98cbd8b4e8553178fd0710d522ab4fd))
* **chart:** look chart covers up 3 at a time (AOTY-153) ([30eef8a](https://github.com/eightyeighteyes/aoty-chart-toy/commit/30eef8a76870caafb0e5229d3a97720f57bac93d))
* **chart:** look covers up 3 at a time (AOTY-153) ([0485ed6](https://github.com/eightyeighteyes/aoty-chart-toy/commit/0485ed6acb8d2fe7bee185f4bc0a41e74e516560))
* **chart:** publish a new chart before its cover lookups, then again with covers (AOTY-152) ([a6b1e48](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a6b1e48339d6852cc68753af4f798aa2315f5c2f))
* **chart:** publish a new chart before its cover lookups, then again with covers (AOTY-152) ([aad4cc3](https://github.com/eightyeighteyes/aoty-chart-toy/commit/aad4cc3f2dc285a1ef5fdc190eeec6abbfa3730a))
* **chart:** reuse albums items across the builds in one run (AOTY-150) ([8bb9316](https://github.com/eightyeighteyes/aoty-chart-toy/commit/8bb9316ec6e5b98df082d217d02b9d6f4a604676))
* **chart:** reuse albums items across the builds in one run (AOTY-150) ([00f4865](https://github.com/eightyeighteyes/aoty-chart-toy/commit/00f4865a1fcbdfacdfd84bc407529bef5789d109))
* **chart:** the pending pass's GSI query and one-time migration (AOTY-127) ([2404086](https://github.com/eightyeighteyes/aoty-chart-toy/commit/24040867c797952bf0cb37fa363431439aef4d34))
* find pending users through a sparse GSI, not a users-table Scan (AOTY-127) ([17d2445](https://github.com/eightyeighteyes/aoty-chart-toy/commit/17d24453060dbbaf3ae5663eada9dc848af034ed))
* **lastfm:** make Client pacing thread-safe (AOTY-153) ([058a0eb](https://github.com/eightyeighteyes/aoty-chart-toy/commit/058a0ebede95ef74997e4499f2e7dc951457874f))

## [1.13.0](https://github.com/eightyeighteyes/aoty-chart-toy/compare/v1.12.0...v1.13.0) (2026-11-30)


### Features

* **previews:** a default link preview image for the intro and cover-less charts ([6fb12e3](https://github.com/eightyeighteyes/aoty-chart-toy/commit/6fb12e30902445122db2999b7f8a9a685f1ac9f4))
* **previews:** a default link preview image for the intro and cover-less charts ([d02152a](https://github.com/eightyeighteyes/aoty-chart-toy/commit/d02152ac9b7d4df0fde5df860f8b1520456b9523))
* **web:** a "make your own chart" form under charts for visitors without one ([4eb84da](https://github.com/eightyeighteyes/aoty-chart-toy/commit/4eb84dade2f23ae67408e4cc3359610619a54a1a))
* **web:** a "make your own chart" form under charts for visitors without one ([cf8dd90](https://github.com/eightyeighteyes/aoty-chart-toy/commit/cf8dd90ccf999c032ae2bd3ebe9513a49ab377a1))
* **web:** plainer front-page copy and a redrawn default preview (AOTY-113) ([977cb2d](https://github.com/eightyeighteyes/aoty-chart-toy/commit/977cb2d6e5fb2dcc7c08d61454d3226e62e4b3a0))
* **web:** plainer front-page copy and a redrawn default preview (AOTY-113) ([790bffc](https://github.com/eightyeighteyes/aoty-chart-toy/commit/790bffc44518272d642a2c475ce237f5848c7bc7))
* **web:** the eyebrow on chart pages links to the intro ([1c4d75d](https://github.com/eightyeighteyes/aoty-chart-toy/commit/1c4d75d3a3a3162b95bf0dc4df305e14ddae3b52))
* **web:** the eyebrow on chart pages links to the intro ([ebd04e1](https://github.com/eightyeighteyes/aoty-chart-toy/commit/ebd04e1625eaba85efcf9f4cfbd7c0493b52fbf2))


### Bug Fixes

* **index:** re-check a null when a new dump has any match for it ([7745ccd](https://github.com/eightyeighteyes/aoty-chart-toy/commit/7745ccd6765f94b10fdaf0a6b7c9ee453ecea98b))
* **mb:** match an artist credited with or without a leading "The" ([ddd80d4](https://github.com/eightyeighteyes/aoty-chart-toy/commit/ddd80d4ee2979a31d4e2f8790c72c74a01e4b817))
* **mb:** match an artist credited with or without a leading "The" ([fe23834](https://github.com/eightyeighteyes/aoty-chart-toy/commit/fe238341be6b34e32c0b3d03e4a74572d0e86c2f))
* **mb:** retry nulls when a dump gains a match, and fall back to the index on a live miss ([624c64f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/624c64f0fe24f3b831a82c53fbb12364ccd83a62))
* **mb:** store the index's untrusted answer when the live search misses ([85b102b](https://github.com/eightyeighteyes/aoty-chart-toy/commit/85b102b20834e97aee0c7927b22c185b42c09be6))
* **web:** the default preview's subtitle breaks into two lines, no comma (AOTY-113) ([af43eda](https://github.com/eightyeighteyes/aoty-chart-toy/commit/af43edaf50aedac9acc097ab7f9627b4f7844eab))
* **web:** the intro's "in records" always gets its own line (AOTY-113) ([2a3ce28](https://github.com/eightyeighteyes/aoty-chart-toy/commit/2a3ce28ad47d036efaa2c4564c5a7a0fae1ee0c9))
* **web:** the intro's "in records" always gets its own line (AOTY-113) ([28dcb92](https://github.com/eightyeighteyes/aoty-chart-toy/commit/28dcb923b2a6f0dda816d33f8b30d966ffe15bec))
* **web:** the shell's description is two sentences, no comma (AOTY-113) ([faed9bf](https://github.com/eightyeighteyes/aoty-chart-toy/commit/faed9bf9803631a5b557e308d03bff90c47313c1))
* **web:** the shell's description is two sentences, no comma (AOTY-113) ([890549b](https://github.com/eightyeighteyes/aoty-chart-toy/commit/890549be09e06b86522326a159fbdd293ed466c1))

## [1.12.0](https://github.com/eightyeighteyes/aoty-chart-toy/compare/v1.11.0...v1.12.0) (2026-11-29)


### Features

* **web:** make sign-in and groups easy to find ([7cda0e6](https://github.com/eightyeighteyes/aoty-chart-toy/commit/7cda0e68bee487ae24851c205c613bd47bcb4e5d))
* **web:** make sign-in and groups easy to find ([554d31a](https://github.com/eightyeighteyes/aoty-chart-toy/commit/554d31a928c64a79474d1aad8b00b87638e21eef))

## [1.11.0](https://github.com/eightyeighteyes/aoty-chart-toy/compare/v1.10.1...v1.11.0) (2026-11-28)


### Features

* **api:** page backgrounds: stored, random for new pages, owner-set (AOTY-96) ([3faec6d](https://github.com/eightyeighteyes/aoty-chart-toy/commit/3faec6d929e73edd8264f05c3e65434363ee036e))
* bokeh is a page background, a pick and a random start (AOTY-102) ([0f4c362](https://github.com/eightyeighteyes/aoty-chart-toy/commit/0f4c3626c9a2fa6774439c42751caec481c34d2a))
* chapel is a page background, a pick and a random start (AOTY-103) ([1b65640](https://github.com/eightyeighteyes/aoty-chart-toy/commit/1b656401ef5b2607b2e2de12a58cc11d51543172))
* **chart:** charts carry the page's background (AOTY-96) ([522f8d7](https://github.com/eightyeighteyes/aoty-chart-toy/commit/522f8d703a3ef73a6059f35fb89f834639d80741))
* halation is a page background, a pick and a random start (AOTY-99) ([32d4686](https://github.com/eightyeighteyes/aoty-chart-toy/commit/32d46866691455ea0de878a75c8e3a4dc80f2d59))
* page backgrounds, stored per page and set by the owner (AOTY-96) ([24f3033](https://github.com/eightyeighteyes/aoty-chart-toy/commit/24f3033ed7fe30d1380a879228d46662c958c8d1))
* Sparks background, kamp's campfire sparks on Canvas 2D (AOTY-100) ([4323a2c](https://github.com/eightyeighteyes/aoty-chart-toy/commit/4323a2cffb516522cc5031d96954dd044c6268ce))
* sparks is a page background, a pick and a random start (AOTY-100) ([4f3c34c](https://github.com/eightyeighteyes/aoty-chart-toy/commit/4f3c34cb20a9d83bd03df4cf7fb1d127f385bc5c))
* **web:** background registry, loaded on demand (AOTY-77) ([3d6eb24](https://github.com/eightyeighteyes/aoty-chart-toy/commit/3d6eb242faa79338cefab25c4db441e2a7e0c3a7))
* **web:** Bokeh background, on a new Canvas 2D base (AOTY-102) ([774a437](https://github.com/eightyeighteyes/aoty-chart-toy/commit/774a437b56104d53bf8e873541a49f8907a921e2))
* **web:** Bokeh, kamp's soft drifting orbs, on runCanvas (AOTY-102) ([d6936df](https://github.com/eightyeighteyes/aoty-chart-toy/commit/d6936df323e45386c734241bdfeca8de1c768817))
* **web:** Chapel background, on a shared WebGL loop (AOTY-103) ([c623c01](https://github.com/eightyeighteyes/aoty-chart-toy/commit/c623c01faddd19022556b8185b50daa30d6b7d3e))
* **web:** Chapel, kamp's breathing colour fields, on runShader (AOTY-103) ([5d0986f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/5d0986f7d17b1ec21ecc7ab196fc1aae8c3ebfef))
* **web:** Halation background, film grain, dust and light leaks (AOTY-99) ([679d224](https://github.com/eightyeighteyes/aoty-chart-toy/commit/679d224902061e885d0e7b3292a5d6287f5a5def))
* **web:** Halation, kamp's film grain, dust and light leaks, on runShader (AOTY-99) ([2185df5](https://github.com/eightyeighteyes/aoty-chart-toy/commit/2185df55920b8043fa1b148e7406eb62a07dd809))
* **web:** load backgrounds on demand from a registry (AOTY-77) ([636ec6b](https://github.com/eightyeighteyes/aoty-chart-toy/commit/636ec6bf92849ae724aecc38c257262d1dec5eb9))
* **web:** RecolorDips, kamp's staggered recolour, shared in backgrounds.js (AOTY-101) ([b9da868](https://github.com/eightyeighteyes/aoty-chart-toy/commit/b9da868d93a97020041744e6182afe0426a9842b))
* **web:** share layout and image preview (AOTY-98) ([0c5267a](https://github.com/eightyeighteyes/aoty-chart-toy/commit/0c5267aa68679eb54450709402a5a20740001cbe))
* **web:** Sparks, kamp's campfire sparks in cover colours, on runCanvas (AOTY-100) ([dce8c16](https://github.com/eightyeighteyes/aoty-chart-toy/commit/dce8c165c28c847c1b81f64a9657da0840a01f84))
* **web:** the owner's background picker (AOTY-96) ([223163b](https://github.com/eightyeighteyes/aoty-chart-toy/commit/223163b294d8ab409c7f80b8ac163e17b25452b6))
* **web:** the page's background on first visits and charts (AOTY-96) ([f273e37](https://github.com/eightyeighteyes/aoty-chart-toy/commit/f273e3727500d2664f629484610db6f6fd32a02e))
* **web:** Wintermute, kamp's multihued snowfall, on runCanvas (AOTY-101) ([617bed8](https://github.com/eightyeighteyes/aoty-chart-toy/commit/617bed8b1aaf0fe63428fd3d878922a3101bd0e5))
* Wintermute background, kamp's multihued snowfall on Canvas 2D (AOTY-101) ([d3c9bcd](https://github.com/eightyeighteyes/aoty-chart-toy/commit/d3c9bcd50edc27fd87b725b778fcb018f4980cb4))
* wintermute is a page background, a pick and a random start (AOTY-101) ([2fa50e3](https://github.com/eightyeighteyes/aoty-chart-toy/commit/2fa50e3b5b933c5ba82ae634994bc11def39b19b))


### Bug Fixes

* **tools:** preview newbies get a random start background, as new pages do ([abad6f7](https://github.com/eightyeighteyes/aoty-chart-toy/commit/abad6f7c19bd39ba636281c3263f608a39a19f64))
* **web:** the share image preview uses a data: URL (AOTY-106) ([80813b4](https://github.com/eightyeighteyes/aoty-chart-toy/commit/80813b47689c9de2a6e5759b383fc0dec69fcd7a))
* **web:** the share image preview uses a data: URL (AOTY-106) ([f424b4c](https://github.com/eightyeighteyes/aoty-chart-toy/commit/f424b4cc898390036d45af31fcd01ad93ca280a5))
* **web:** tool messages go in a fixed-height status rail, never beside a button ([f12b05b](https://github.com/eightyeighteyes/aoty-chart-toy/commit/f12b05bd659c260a48340caa7ed7da41a7641945))
* **web:** tool messages go in a fixed-height status rail, never beside a button ([73a3fc9](https://github.com/eightyeighteyes/aoty-chart-toy/commit/73a3fc972435d4096f8da7b7302ba7e4813bb655))

## [1.10.1](https://github.com/eightyeighteyes/aoty-chart-toy/compare/v1.10.0...v1.10.1) (2026-11-28)


### Bug Fixes

* **card:** load the packed page modules as CommonJS (AOTY-104) ([f3102c4](https://github.com/eightyeighteyes/aoty-chart-toy/commit/f3102c45ab1c9aaad8b85760b078e3cf00c8a59f))
* **card:** load the packed page modules as CommonJS (AOTY-104) ([121f9d6](https://github.com/eightyeighteyes/aoty-chart-toy/commit/121f9d614f983b2e6733864281213c7a941c7596))

## [1.10.0](https://github.com/eightyeighteyes/aoty-chart-toy/compare/v1.9.0...v1.10.0) (2026-11-28)


### Features

* **api:** group limits and pause_groups (AOTY-53) ([4215f44](https://github.com/eightyeighteyes/aoty-chart-toy/commit/4215f449762d68c1d3c9ba97deafdacec60330bc))
* **api:** members can leave a group and block future adds (AOTY-49) ([09cc661](https://github.com/eightyeighteyes/aoty-chart-toy/commit/09cc661e20a78b21b6dc460aca12ef47c472f2b4))
* **card:** a Node Lambda that renders the preview card (AOTY-91) ([652f687](https://github.com/eightyeighteyes/aoty-chart-toy/commit/652f6875b506e81f106ec8c6d476e096a969fbb6))
* **card:** link previews use the landscape card (AOTY-95) ([05a5024](https://github.com/eightyeighteyes/aoty-chart-toy/commit/05a50249ed209669a5365843cf7a11abc3015f89))
* **chart:** a link preview page beside every chart (AOTY-85) ([961397e](https://github.com/eightyeighteyes/aoty-chart-toy/commit/961397e1bdb433df0f85883412d2e50154a9fe7b))
* **chart:** use the rendered card in link previews (AOTY-91) ([995d376](https://github.com/eightyeighteyes/aoty-chart-toy/commit/995d376bee2171d18bf75957ca3298261b7760cf))
* consent before analytics (AOTY-28) ([9e06325](https://github.com/eightyeighteyes/aoty-chart-toy/commit/9e063253d2eddaf11d817357cbfb88dcdf007512))
* guardrails and alarms for groups (AOTY-53) ([bbd0b8b](https://github.com/eightyeighteyes/aoty-chart-toy/commit/bbd0b8b3b068a42584a345fe967eab63833c55ad))
* **guardrails:** group knobs (AOTY-53) ([281b027](https://github.com/eightyeighteyes/aoty-chart-toy/commit/281b02751d24cdc0b9ece88c9f1cb35eebf6d2ce))
* **infra:** alarm on dropped recursive invocations (AOTY-58) ([0d872a7](https://github.com/eightyeighteyes/aoty-chart-toy/commit/0d872a74f5dffc693210e287c00168d6e1f4f753))
* **infra:** alarms for sign-in and chart failures (AOTY-53) ([6f51487](https://github.com/eightyeighteyes/aoty-chart-toy/commit/6f51487e6f5d55c32ca885450c156d687a6d288b))
* **infra:** the api may batch-read group metas (AOTY-49) ([670905e](https://github.com/eightyeighteyes/aoty-chart-toy/commit/670905e6c46c09caff80912f4d967c01e10eba59))
* **infra:** the card Lambda (AOTY-91) ([a06d4f8](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a06d4f834db8c909701f341a5c99d1bcab37d38d))
* **infra:** visits by page type on the dashboard (AOTY-64) ([1d30da1](https://github.com/eightyeighteyes/aoty-chart-toy/commit/1d30da1b4b7d702c7da488791222ad7185138052))
* **infra:** visits by page type on the dashboard (AOTY-64) ([3a50cbe](https://github.com/eightyeighteyes/aoty-chart-toy/commit/3a50cbe8f5f118740b1def8e48099ad8b0be91e4))
* landscape 1200x630 link preview card (AOTY-95) ([327a6e1](https://github.com/eightyeighteyes/aoty-chart-toy/commit/327a6e1a39ed79aad84539c933d6618c1ee23ccf))
* leave groups and block future adds (AOTY-49) ([73d29a6](https://github.com/eightyeighteyes/aoty-chart-toy/commit/73d29a6cbe8c12a9c89e3e775c144f8fc94032bf))
* link previews show the chart's [#1](https://github.com/eightyeighteyes/aoty-chart-toy/issues/1) (AOTY-85) ([d48c360](https://github.com/eightyeighteyes/aoty-chart-toy/commit/d48c3600f5be4454359054c8b901e61ea3a6107e))
* metrics for sign-in failures and group builds (AOTY-53) ([378bdc6](https://github.com/eightyeighteyes/aoty-chart-toy/commit/378bdc6cab8cf3c588dcf0b7e70af78074ea658d))
* rendered share cards in link previews (AOTY-91) ([e046a0d](https://github.com/eightyeighteyes/aoty-chart-toy/commit/e046a0d00f1fd4d01cb37f327b0cef282efc8e55))
* **tools:** load test with groups (AOTY-53) ([41aab77](https://github.com/eightyeighteyes/aoty-chart-toy/commit/41aab77b412dcf6a778969e9095f638c2e96fe85))
* **web:** a landscape 1200x630 share card layout (AOTY-95) ([41b10d4](https://github.com/eightyeighteyes/aoty-chart-toy/commit/41b10d4275d0fea67ef824ec5dddcc5b36eea073))
* **web:** a shared consent choice and banner (AOTY-28) ([7d33a5f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/7d33a5f25ed09543ade0a1e82b8055e15713bf3a))
* **web:** a stalled first visit keeps watching (AOTY-79) ([bd94a07](https://github.com/eightyeighteyes/aoty-chart-toy/commit/bd94a07bb09f3b378c4b3ab34f89416c2ef9ae3d))
* **web:** generic preview tags in the shell (AOTY-85) ([0e024ea](https://github.com/eightyeighteyes/aoty-chart-toy/commit/0e024ea37edfdfc0e08c60cadff7cd480cb39289))
* **web:** leave groups and block adds from "your groups" (AOTY-49) ([45df5a1](https://github.com/eightyeighteyes/aoty-chart-toy/commit/45df5a17f40d61295126f23d1c87d3ebbae681b2))
* **web:** load analytics only after consent (AOTY-28) ([87d6f9f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/87d6f9fdfe72555cf63425a94725d1ba8e090eb0))
* **web:** short share links for names that start with an underscore (AOTY-89) ([7855b1c](https://github.com/eightyeighteyes/aoty-chart-toy/commit/7855b1cc0cd0ddca7fa524f3426dd5828a91eefc))
* **web:** short share links for underscore names (AOTY-89) ([5bede4f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/5bede4f37d20d1e3eed4d09e4e4e115a9c5edc18))
* **web:** the consent banner reads kamp.fm's colour tokens too (AOTY-28) ([7ccc6b1](https://github.com/eightyeighteyes/aoty-chart-toy/commit/7ccc6b1f1cdf8c47605a2d3db24b40f2b2230c11))
* **web:** wait_abandoned and the events audit (AOTY-28) ([1392a47](https://github.com/eightyeighteyes/aoty-chart-toy/commit/1392a476031898a36be2ae7453764fe87b1a27d1))


### Bug Fixes

* accept Last.fm usernames that start with an underscore (AOTY-80) ([80922cf](https://github.com/eightyeighteyes/aoty-chart-toy/commit/80922cfd3c04f00749bb553510a7d96517e071cb))
* accept Last.fm usernames that start with an underscore (AOTY-80) ([99cb73b](https://github.com/eightyeighteyes/aoty-chart-toy/commit/99cb73bb52b6879536a8709471250efa755ed9eb))
* **infra:** start the mb lane every 5 minutes (AOTY-58) ([033f626](https://github.com/eightyeighteyes/aoty-chart-toy/commit/033f626dcb8007ea744046cb036ffdfffa4171a4))
* **mb:** stop invoking itself; the schedule starts the next run (AOTY-58) ([cd5d174](https://github.com/eightyeighteyes/aoty-chart-toy/commit/cd5d1740ea93e7d732522076ee398667d27d1170))
* **mb:** stop the self-invoke chain; start runs from a 5-minute schedule (AOTY-58) ([a805a03](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a805a03a3da72899f58f2e025a13ca3952675b5b))
* never tell waiting people to close the tab (AOTY-79) ([d38bb4b](https://github.com/eightyeighteyes/aoty-chart-toy/commit/d38bb4be91333d45f471cd33741db3352c92756d))
* **web:** give the intro its own main landmark (AOTY-45) ([96cf1a2](https://github.com/eightyeighteyes/aoty-chart-toy/commit/96cf1a227221115f73d98757749def659ee6614a))
* **web:** give the intro its own main landmark (AOTY-45) ([b6c871c](https://github.com/eightyeighteyes/aoty-chart-toy/commit/b6c871cf55eaf29429ce251184c38220a57f4dd2))
* **web:** the landscape card's caption and link line up with its names (AOTY-95) ([46c9940](https://github.com/eightyeighteyes/aoty-chart-toy/commit/46c9940c58d7130a434401b5f972b2e489de6ce9))
* **web:** the queue line keeps people on the page (AOTY-79) ([0c559f7](https://github.com/eightyeighteyes/aoty-chart-toy/commit/0c559f7ec76f59d3753bf309b22055629d265164))

## [1.9.0](https://github.com/eightyeighteyes/aoty-chart-toy/compare/v1.8.0...v1.9.0) (2026-11-27)


### Features

* **build:** short host for prod share links ([e230160](https://github.com/eightyeighteyes/aoty-chart-toy/commit/e23016080f4a40a1987fd23f8edf18989dec9108))
* **chart:** carry each album's Last.fm name ([2e797c9](https://github.com/eightyeighteyes/aoty-chart-toy/commit/2e797c9c2a0c61b79613a53064cf676cbe819b65))
* link chart albums and names to Last.fm (AOTY-43) ([ccf0aad](https://github.com/eightyeighteyes/aoty-chart-toy/commit/ccf0aad96f9cdd1c04bedaafeddbb72d30700d49))
* share links for user and group pages (AOTY-84) ([c877daa](https://github.com/eightyeighteyes/aoty-chart-toy/commit/c877daa2ef70e8d124ecf397a0d4af18de64b052))
* **web:** 9:16 story share images (AOTY-72) ([334f9c6](https://github.com/eightyeighteyes/aoty-chart-toy/commit/334f9c62beeb78b2096a418f3e36491de5283c69))
* **web:** a 9:16 story layout for the share image (AOTY-72) ([0867d13](https://github.com/eightyeighteyes/aoty-chart-toy/commit/0867d133c491b05cef289ccbd6b4768e582a123e))
* **web:** count the story format and its switch (AOTY-72) ([c562ba1](https://github.com/eightyeighteyes/aoty-chart-toy/commit/c562ba1998753b0432e97e916972ab67a6adb280))
* **web:** draw and share the top-album image (AOTY-70) ([01eb223](https://github.com/eightyeighteyes/aoty-chart-toy/commit/01eb223a4e13be63ee13ef33efdcf3609c8421d8))
* **web:** Last.fm album URLs ([816c6b9](https://github.com/eightyeighteyes/aoty-chart-toy/commit/816c6b96a6c51f381cb04fd44433a34bbb7c9bdd))
* **web:** link albums and names to Last.fm ([fba6702](https://github.com/eightyeighteyes/aoty-chart-toy/commit/fba6702b707f65d9983195200a9c8bf69a0939ae))
* **web:** pick a square or story share image (AOTY-72) ([af06a6f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/af06a6f0fd276d026d5dbc28b0c067c3bdb3464c))
* **web:** share a group's [#1](https://github.com/eightyeighteyes/aoty-chart-toy/issues/1) as a square image (AOTY-71) ([5875f28](https://github.com/eightyeighteyes/aoty-chart-toy/commit/5875f28069298925aa1517647759b1b9a5ff32d0))
* **web:** share a group's [#1](https://github.com/eightyeighteyes/aoty-chart-toy/issues/1) as a square image (AOTY-71) ([a855e20](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a855e203075fdafc7ae229db7e88918f89a6de89))
* **web:** share button on user pages, native share on touch ([8ac0c9c](https://github.com/eightyeighteyes/aoty-chart-toy/commit/8ac0c9c34b5047856eb4bed0f25c63f19790db2d))
* **web:** share card layout (AOTY-70) ([7af4c3b](https://github.com/eightyeighteyes/aoty-chart-toy/commit/7af4c3bb92e850c6b067f616e0b6c33ac2ee7b25))
* **web:** share image button and its rules (AOTY-70) ([6bc13d8](https://github.com/eightyeighteyes/aoty-chart-toy/commit/6bc13d817aac9c02de61e50e4b1d54fa44939c3f))
* **web:** share links, short on prod ([8fdbd2c](https://github.com/eightyeighteyes/aoty-chart-toy/commit/8fdbd2c75c450aeb7f2b641d0758a3577e514adb))
* **web:** share your [#1](https://github.com/eightyeighteyes/aoty-chart-toy/issues/1) as a square image (AOTY-70) ([3630adc](https://github.com/eightyeighteyes/aoty-chart-toy/commit/3630adc7c84ede2cb6a11c5da33152847ec9b44c))
* **web:** share your top 10 as an image (AOTY-74) ([30c29c5](https://github.com/eightyeighteyes/aoty-chart-toy/commit/30c29c5d8f49418d7d45a9559cc779ad0a9c205c))
* **web:** share your top 10 as an image (AOTY-74) ([69b0ba6](https://github.com/eightyeighteyes/aoty-chart-toy/commit/69b0ba6d1e1a5bb5df70bf8a81705b8c944744e1))
* **web:** share your top 3 as an image (AOTY-73) ([6608815](https://github.com/eightyeighteyes/aoty-chart-toy/commit/6608815af2b05cae3a9034d4fba6d3950565c5a3))
* **web:** share your top 3 as an image (AOTY-73) ([622a471](https://github.com/eightyeighteyes/aoty-chart-toy/commit/622a471684a67021bac82e7533b92059b5085bda))
* **web:** the group's on-screen [#1](https://github.com/eightyeighteyes/aoty-chart-toy/issues/1) for the share image (AOTY-71) ([86e1a31](https://github.com/eightyeighteyes/aoty-chart-toy/commit/86e1a31c797ee1592916d6e788369148a0d4a66e))
* **web:** the top 3 on screen and the image's content rule (AOTY-73) ([b4af94a](https://github.com/eightyeighteyes/aoty-chart-toy/commit/b4af94acd38bceb42cae3491878dca6b193f5100))
* **web:** top 10 in the image's content rule, falling back to top 3 (AOTY-74) ([f4e84ea](https://github.com/eightyeighteyes/aoty-chart-toy/commit/f4e84eac33ab260d5cf04d0066e116bd131665d8))
* **web:** top 10 share card layouts (AOTY-74) ([9a38724](https://github.com/eightyeighteyes/aoty-chart-toy/commit/9a38724ac3e6afb8c1bc7fd0afd493419342801d))
* **web:** top 3 share card layouts (AOTY-73) ([63f319c](https://github.com/eightyeighteyes/aoty-chart-toy/commit/63f319c152213149cd4ad5533e74d39d953af637))

## [1.8.0](https://github.com/eightyeighteyes/aoty-chart-toy/compare/v1.7.0...v1.8.0) (2026-11-26)


### Features

* **tools:** rebuild every chart in an env ([b0275d5](https://github.com/eightyeighteyes/aoty-chart-toy/commit/b0275d51f036abc3823490b577d7bcb13c94e47f))


### Bug Fixes

* **chart:** count short EPs and other non-album types as singles ([84b3e79](https://github.com/eightyeighteyes/aoty-chart-toy/commit/84b3e7976c0a49bff6446dd684a49e109f022341))
* **chart:** count short EPs and other non-album types as singles (AOTY-82) ([2ce1d27](https://github.com/eightyeighteyes/aoty-chart-toy/commit/2ce1d27bf2fe64caa9564a87c169f1922f091d85))

## [1.7.0](https://github.com/eightyeighteyes/aoty-chart-toy/compare/v1.6.0...v1.7.0) (2026-11-26)


### Features

* a page's theme doesn't wait for its chart ([bf4a695](https://github.com/eightyeighteyes/aoty-chart-toy/commit/bf4a6950b89495d8452167ee808ed549432cba6a))
* **api:** group owners save their page's theme ([127f539](https://github.com/eightyeighteyes/aoty-chart-toy/commit/127f5396f12bb3482b613f2e50540267d3e17f89))
* **api:** owners save their page's theme ([65005a1](https://github.com/eightyeighteyes/aoty-chart-toy/commit/65005a197b31a286a61ce1ae4f08931bdb65fdbb))
* By Listener / By Play / Weighted rankings; By Track and singles go (AOTY-63) ([48dcac8](https://github.com/eightyeighteyes/aoty-chart-toy/commit/48dcac89fcc9c6440e544129128c0a05c493b879))
* **chart:** charts carry their owner's theme; a restyle event ([9605589](https://github.com/eightyeighteyes/aoty-chart-toy/commit/960558974cfe4f6180a31e07eabb2defd47a37cc))
* **chart:** group By Album ranks listeners first, then album plays ([0251bcc](https://github.com/eightyeighteyes/aoty-chart-toy/commit/0251bcccec51ba32163760bf4816dcf4df989424))
* **chart:** group charts carry their theme; a group restyle ([e5dcf01](https://github.com/eightyeighteyes/aoty-chart-toy/commit/e5dcf0109563ace457b5a2319148b51c9b766900))
* **chart:** rankings are By Listener, By Play and Weighted; no By Track ([ece8b42](https://github.com/eightyeighteyes/aoty-chart-toy/commit/ece8b425a7043183174b710c1160434c69ddd670))
* group owners pick their group page's theme (AOTY-76) ([b589d0e](https://github.com/eightyeighteyes/aoty-chart-toy/commit/b589d0ed857d7e9ff89094c36105dfdbcfe3b210))
* owners pick their chart page's theme, kamp palettes and "album of the year" (AOTY-65) ([842e896](https://github.com/eightyeighteyes/aoty-chart-toy/commit/842e8961031445b403e7e43087c76fae17db8968))
* **web:** album of the year first, presets in rainbow order, poster reads "oranger" ([db87cb0](https://github.com/eightyeighteyes/aoty-chart-toy/commit/db87cb0a748922f0307ffb7280cc11558fa7c754))
* **web:** borealis.js, ported from kamp ([cd1c1be](https://github.com/eightyeighteyes/aoty-chart-toy/commit/cd1c1be26cb276e77d6f49fa9869fc0a214ef2c5))
* **web:** By Listener / By Play / Weighted switch on groups; user pages lose it ([003f1a1](https://github.com/eightyeighteyes/aoty-chart-toy/commit/003f1a1191088d6181321c4387d5752c5cc0435e))
* **web:** group ranking copy names listeners first ([154d720](https://github.com/eightyeighteyes/aoty-chart-toy/commit/154d720c32456939cb1cab94b9e3299a6aee5e39))
* **web:** kamp's Borealis behind the first visit; GPLv3 (AOTY-67) ([f198800](https://github.com/eightyeighteyes/aoty-chart-toy/commit/f198800081d2d8001fbfa8605ace04555da1a153))
* **web:** light themes, gabbie among them (AOTY-75) ([9b589ec](https://github.com/eightyeighteyes/aoty-chart-toy/commit/9b589ecc9581f83dfebae7e6409cc90a43d1b514))
* **web:** remember a page's theme to avoid a dark flash ([c3e5ef6](https://github.com/eightyeighteyes/aoty-chart-toy/commit/c3e5ef6094b9858f510e10e99616d0d117936f8f))
* **web:** seven light themes, gabbie among them ([33566e8](https://github.com/eightyeighteyes/aoty-chart-toy/commit/33566e86a8e59c7e1b64d45e0c0448bdd0d3776c))
* **web:** the aurora behind the first visit ([429d79c](https://github.com/eightyeighteyes/aoty-chart-toy/commit/429d79cd37956b75bd6f05934da0f2cc27feb557))
* **web:** the cover wall drifts in rows ([c3d9afb](https://github.com/eightyeighteyes/aoty-chart-toy/commit/c3d9afb95263dc92b7aa4701a6fdecaa23b3eb0f))
* **web:** the cover wall drifts in rows (AOTY-68) ([e3d46cb](https://github.com/eightyeighteyes/aoty-chart-toy/commit/e3d46cb72e4fc916ca1521014261c5f36b61d3bb))
* **web:** the cover wall shows only covers that loaded ([fe74553](https://github.com/eightyeighteyes/aoty-chart-toy/commit/fe745537d584dd4d3780c3dc7704f30cfdc9fb3a))
* **web:** the cover wall shows only covers that loaded (AOTY-66) ([8619145](https://github.com/eightyeighteyes/aoty-chart-toy/commit/861914548d1d07828fef993996cc740090ac7722))
* **web:** the theme picker on group pages ([304a2a4](https://github.com/eightyeighteyes/aoty-chart-toy/commit/304a2a459d77a01c902dc553ad69ae2553a52b26))
* **web:** theme picker and "album of the year" colours ([08c7032](https://github.com/eightyeighteyes/aoty-chart-toy/commit/08c7032e4b33ac217c2f1d22589f76b00902af4d))
* **web:** theme tokens and a pure theme module ([3edfe36](https://github.com/eightyeighteyes/aoty-chart-toy/commit/3edfe361291505f30bdc053cdeb6b0e0e1b71fab))


### Bug Fixes

* **api:** give Last.fm 10 s to answer a new user's check ([26fe40d](https://github.com/eightyeighteyes/aoty-chart-toy/commit/26fe40d324880df715a0c4bb04391bedbb7e0a7f))
* new users refused when Last.fm answers slower than 3 s (AOTY-81) ([cbd0068](https://github.com/eightyeighteyes/aoty-chart-toy/commit/cbd0068fe8efb3d040319c0e9578c94466e286b6))
* **web:** a just-queued first visit polls at the normal pace ([dc07155](https://github.com/eightyeighteyes/aoty-chart-toy/commit/dc071558528f1ff785c616cea67b2462b7ad4c86))
* **web:** in-line polling goes by place in line ([33c8bf9](https://github.com/eightyeighteyes/aoty-chart-toy/commit/33c8bf91fd4b35ae9d61ebe6e83e791276193310))
* **web:** in-line polling goes by place in line (AOTY-78) ([8fc8525](https://github.com/eightyeighteyes/aoty-chart-toy/commit/8fc8525caf5fdd0f287b7fe0a984228d13d5d2bf))
* **web:** keep kamp's own colours wherever they pass contrast ([e742f28](https://github.com/eightyeighteyes/aoty-chart-toy/commit/e742f28b814ec1a6cbcddb715b8606d515dc185b))
* **web:** say Last.fm isn't answering instead of "couldn't update" ([1b3713c](https://github.com/eightyeighteyes/aoty-chart-toy/commit/1b3713cc79b1761462b59386b6c7ef49b9fcdd57))
* **web:** the aurora no longer hides the page ([aa6f521](https://github.com/eightyeighteyes/aoty-chart-toy/commit/aa6f52198dc6c76750d3ab7277ccd91a2ef2dad0))
* **web:** theme save errors go by the answer's error word ([ecd26a7](https://github.com/eightyeighteyes/aoty-chart-toy/commit/ecd26a77ef4270ce9293c9dd28b07f4e23619d28))

## [1.6.0](https://github.com/eightyeighteyes/aoty-chart-toy/compare/v1.5.0...v1.6.0) (2026-11-24)


### Features

* **web:** analytics on every page (AOTY-38) ([07a20dd](https://github.com/eightyeighteyes/aoty-chart-toy/commit/07a20dd6daf1685cf42a0a70843d4a873df2f80e))
* **web:** build the shell with an optional GA measurement id ([fa8148d](https://github.com/eightyeighteyes/aoty-chart-toy/commit/fa8148d9449eac0bb8f2e299a2e050bd28f3fb37))
* **web:** kampstats analytics wrapper with templated paths ([a223f16](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a223f163ce6feada94323d1c8faf153cd6a1e673))
* **web:** page views and events on every page ([4bc7f03](https://github.com/eightyeighteyes/aoty-chart-toy/commit/4bc7f035e65a4f4538694a661c4121cc1b881c87))

## [1.5.0](https://github.com/eightyeighteyes/aoty-chart-toy/compare/v1.4.0...v1.5.0) (2026-11-24)


### Features

* **infra:** turn on group writes in prod ([f330d7f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/f330d7f7f82a5cfd65ea966cdf3abc3aeec6c212))
* **infra:** turn on group writes in prod (AOTY-62) ([bae2b52](https://github.com/eightyeighteyes/aoty-chart-toy/commit/bae2b523b8094920bc62216c9f2af78798a78bd2))

## [1.4.0](https://github.com/eightyeighteyes/aoty-chart-toy/compare/v1.3.0...v1.4.0) (2026-11-24)


### Features

* a visit to a group page syncs its members (AOTY-55, AOTY-60) ([a1f3566](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a1f3566d5609e9a4c0c2a0872fe6e16836421cb4))
* **api:** a visit to a group page syncs its members ([f1cd5cc](https://github.com/eightyeighteyes/aoty-chart-toy/commit/f1cd5cce85e8f4e0d3028de6bf5ec55512119b13))
* **api:** api/me says whether group writes are on ([39975b2](https://github.com/eightyeighteyes/aoty-chart-toy/commit/39975b24c99ae3a7007495788d2d16e38d30d67a))
* **api:** owned groups: create, rename, delete, add and remove members ([d2843a8](https://github.com/eightyeighteyes/aoty-chart-toy/commit/d2843a83f6273f239238a3b1c909afd0bbcf7b95))
* **api:** sign in with Last.fm (AOTY-47) ([ee90909](https://github.com/eightyeighteyes/aoty-chart-toy/commit/ee909099121dd0f8015d3c1ad64f1f7dd4d0ae3b))
* **api:** sign in with Last.fm: auth/start, auth/callback, me and signout ([a0d6191](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a0d61915eedbc729168c341b5ca72cd93ae9cf28))
* **api:** sign out everywhere revokes every session of the user ([bca5592](https://github.com/eightyeighteyes/aoty-chart-toy/commit/bca5592f009d0e47b525333696260fcc30666639))
* **api:** sign-in routes, the landing-path check and Last.fm's auth URL ([b908048](https://github.com/eightyeighteyes/aoty-chart-toy/commit/b908048730a4fdb58e19a0d25288e160de76e2c9))
* **api:** signed session and sign-in state tokens and cookies ([6f9cc25](https://github.com/eightyeighteyes/aoty-chart-toy/commit/6f9cc25244b3cb3f0dd26dd1d15e07dafec9abac))
* **chart:** build group charts from the groups table ([9b52166](https://github.com/eightyeighteyes/aoty-chart-toy/commit/9b521665de5a51e1f7580cb063423ee2187238c1))
* group editing UI: sign-in row, create, add and remove members, share (AOTY-52) ([1683384](https://github.com/eightyeighteyes/aoty-chart-toy/commit/16833843f86be57ac0561d65848b3659a9e42825))
* **infra:** groups table with member items and a prod write gate ([0975474](https://github.com/eightyeighteyes/aoty-chart-toy/commit/0975474dec19b7f6f262c76d19e1320e803ac83c))
* **infra:** lock prod's api to kamp.fm's CloudFront ([500ba72](https://github.com/eightyeighteyes/aoty-chart-toy/commit/500ba726aebbf9af69170f397570f9a2755ff284))
* **infra:** lock prod's api to kamp.fm's CloudFront ([2a36588](https://github.com/eightyeighteyes/aoty-chart-toy/commit/2a365882ec655f13e0fc1eaad7aa0682cb71dfe7))
* **infra:** lock staging's api to kamp.fm's CloudFront ([306b94a](https://github.com/eightyeighteyes/aoty-chart-toy/commit/306b94ad6d4f62028c710e6690e8c36bc54cbbc9))
* **infra:** lock staging's api to kamp.fm's CloudFront ([e9ccc74](https://github.com/eightyeighteyes/aoty-chart-toy/commit/e9ccc74ae2a64775a232265e9f9c0ee4467a21bf))
* **infra:** sign-in secrets readable by the api alone, and its callback origin ([88ed46e](https://github.com/eightyeighteyes/aoty-chart-toy/commit/88ed46e0af99cdd1538d8ef605a56e8fab5ce72a))
* **lastfm:** signed calls and auth.getSession for sign-in ([0a1042e](https://github.com/eightyeighteyes/aoty-chart-toy/commit/0a1042e656354b2ced90abbc2345346af1d84e8c))
* owned groups table and API (AOTY-48) ([57989ab](https://github.com/eightyeighteyes/aoty-chart-toy/commit/57989abb3fbdc427d32f7e88957a1c08b884ab0a))
* **session:** a revocation cutoff that a session's iat must be after ([693bdfd](https://github.com/eightyeighteyes/aoty-chart-toy/commit/693bdfd63d458d45caa4b0a8f337eb9fef8cabb5))
* sign out everywhere (revocable sessions) ([1b93613](https://github.com/eightyeighteyes/aoty-chart-toy/commit/1b936136e0bce54c8ba3f86608dfd3c09fa0e187))
* **tools:** pre-warm the albums table (AOTY-42) ([ee4462d](https://github.com/eightyeighteyes/aoty-chart-toy/commit/ee4462d0c0c7d236763a040d69595c4c16bbfc30))
* **tools:** pre-warm the albums table from Last.fm's year tag and top artists ([1a626b1](https://github.com/eightyeighteyes/aoty-chart-toy/commit/1a626b141658c095219bd48f7e7129c14237f47e))
* **tools:** preview a group page visit's member syncs ([9226a7a](https://github.com/eightyeighteyes/aoty-chart-toy/commit/9226a7aa9e113a5f172315882a9c281e8e378d1b))
* **tools:** preview sign-in and group editing in serve_shell ([961c6a4](https://github.com/eightyeighteyes/aoty-chart-toy/commit/961c6a4f91a8138e3971c997acda8dc456bcb1fe))
* **web:** a group page visit syncs its members ([1084163](https://github.com/eightyeighteyes/aoty-chart-toy/commit/10841638ae124c35b9a6b05bd23f279405d99ae0))
* **web:** a sign out everywhere button ([e2ff61b](https://github.com/eightyeighteyes/aoty-chart-toy/commit/e2ff61b8ae711664dda94c8948aa4a91fd4ad7f2))
* **web:** sign-in row, your groups, and the owner's group editing ([c62eda7](https://github.com/eightyeighteyes/aoty-chart-toy/commit/c62eda71337b04cee5a8c1c9fad7ea5544c1b34c))


### Bug Fixes

* **lastfm:** a made-up sign-in token no longer counts as a Last.fm error ([2f468a2](https://github.com/eightyeighteyes/aoty-chart-toy/commit/2f468a22d01027b848dc8fe7d9548ac0f07c631e))
* **lastfm:** a made-up sign-in token no longer counts as a Last.fm error ([7b4e03a](https://github.com/eightyeighteyes/aoty-chart-toy/commit/7b4e03a1ea5ec9c5bd22809e0ef1d76942b27679))
* **tools:** --sign-in-as lands back under the preview's base, not sandbox's ([0d7cd11](https://github.com/eightyeighteyes/aoty-chart-toy/commit/0d7cd118cda03a601640431c9179846239b32adb))


### Performance Improvements

* **chart:** a burst of member syncs rebuilds each group once ([a2b8fa2](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a2b8fa232c27b48ef6d5fdbabfd4896e23338bfa))

## [1.3.0](https://github.com/eightyeighteyes/aoty-chart-toy/compare/v1.2.0...v1.3.0) (2026-11-23)


### Features

* alarms, uptime check and budget (AOTY-27) ([5722c1b](https://github.com/eightyeighteyes/aoty-chart-toy/commit/5722c1b09de90b33bb10f407eadbbc9833faa284))
* **api:** pause new users and syncs without a deploy ([0127c07](https://github.com/eightyeighteyes/aoty-chart-toy/commit/0127c07aa556e1037479d0cd34cb15d094a729cb))
* **api:** per-IP limit on new usernames ([461f55d](https://github.com/eightyeighteyes/aoty-chart-toy/commit/461f55d87a1c5d133010bee97f89dedf94d4f314))
* **api:** queue position and measured wait ([1f72c6f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/1f72c6f7fc258f13e7401f47799c662018936e5d))
* **api:** refuse user routes that bypass CloudFront ([b88c0f9](https://github.com/eightyeighteyes/aoty-chart-toy/commit/b88c0f9571a89c7ceb46452a0edcb5a13e4aa008))
* **api:** runtime guardrail settings from SSM ([e6e4db6](https://github.com/eightyeighteyes/aoty-chart-toy/commit/e6e4db67cb1fe26867ffc8b4416ded37b1683819))
* **chart:** beta group chart with M0's rules (AOTY-50) ([af4c760](https://github.com/eightyeighteyes/aoty-chart-toy/commit/af4c76016bcf213a6a9cbc9e02c57ed317fddb8d))
* **chart:** group charts for a hand-made beta group, with M0's rules ([744c6bf](https://github.com/eightyeighteyes/aoty-chart-toy/commit/744c6bf6d486e1afc05ab56ab73458f7becc112b))
* CloudWatch dashboard per env and sync/api metrics (AOTY-41) ([ef122df](https://github.com/eightyeighteyes/aoty-chart-toy/commit/ef122df75b51bffff7252814b17501142164a070))
* credits footer and New Bands for Old Heads in the header (AOTY-29) ([a026980](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a02698086710bcda331e89b9b8d7533df5a1a042))
* **groups:** readable slugs for group URLs instead of random ids ([3bad5f0](https://github.com/eightyeighteyes/aoty-chart-toy/commit/3bad5f0a2c96e77d839fc6979446e6b9a7b7a0be))
* **infra:** a CloudWatch dashboard per env; chart-event-age in milliseconds ([f8a79db](https://github.com/eightyeighteyes/aoty-chart-toy/commit/f8a79dbb2e2d7c37bfe0280abc32b56e4e5e1b72))
* **infra:** alarms, alert topic and monthly budget ([31dbc55](https://github.com/eightyeighteyes/aoty-chart-toy/commit/31dbc5588566444465dc3a1f5acd57be32281f1b))
* **infra:** one setting caps sync workers ([d74d775](https://github.com/eightyeighteyes/aoty-chart-toy/commit/d74d775cf54e37bced68dc55226eb8a52e7bf207))
* **lastfm:** LastfmErrors metric for failed Last.fm calls ([7c2a35f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/7c2a35f30924c652ee00ef006e090caa78ea134c))
* **metrics:** api EMF for sync requests, counted at the dispatcher ([06055ee](https://github.com/eightyeighteyes/aoty-chart-toy/commit/06055ee044c21c42a7253281e55e407cee490649))
* **metrics:** Last.fm calls from chart and mb, fake renamed, unknown dump age left out ([b2662f8](https://github.com/eightyeighteyes/aoty-chart-toy/commit/b2662f87af8b828af39af7ac2141817226586e89))
* **metrics:** sync worker EMF and a shared emitter ([bced649](https://github.com/eightyeighteyes/aoty-chart-toy/commit/bced649cb18b59144be69a0085fdd352c05dcb6f))
* surprise-hit guardrails, kill switch and queue screen (AOTY-26) ([69cb678](https://github.com/eightyeighteyes/aoty-chart-toy/commit/69cb678930fb68dc3997d13beecb0b62dea1900f))
* **uptime:** hourly uptime check of kamp.fm ([ae6dd0d](https://github.com/eightyeighteyes/aoty-chart-toy/commit/ae6dd0d0de17f9077b78a8cfa1a268632c6f5069))
* **web:** 'still counting deep cuts' instead of big pending numbers ([a751fc1](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a751fc14eb79177ed73abb007152cd1916de76ea))
* **web:** 'still counting deep cuts' instead of big pending numbers ([77984b8](https://github.com/eightyeighteyes/aoty-chart-toy/commit/77984b8e4451b521da4cf6b2b7fe28d5f9805285))
* **web:** credits footer on every page ([3bed482](https://github.com/eightyeighteyes/aoty-chart-toy/commit/3bed482f49cff6088259b38a65ff923c8b41fee0))
* **web:** group page for the Discord beta (AOTY-51) ([40c4483](https://github.com/eightyeighteyes/aoty-chart-toy/commit/40c44831c1685f770cf44fc3e5d5056d52698534))
* **web:** group page with Weighted, listener dots and the member filter ([8716a7f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/8716a7f639b980071e9e23daf966696c0e3be15a))
* **web:** last.fm profile url helper ([14d9b2f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/14d9b2fa994105fb972a383ee68d4544956c6786))
* **web:** New Bands for Old Heads endorsement in the header ([4bef27e](https://github.com/eightyeighteyes/aoty-chart-toy/commit/4bef27ed4dbee80232f9f93aadd4998af0d93602))
* **web:** request-line queue screen ([a8f7f2e](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a8f7f2e35730b401e37ea7b632b2a74c06c6ee52))


### Bug Fixes

* **api:** a long queue no longer reads as a dead sync ([70cf04a](https://github.com/eightyeighteyes/aoty-chart-toy/commit/70cf04a68298401f6d56e4046e958b27ec565cfd))
* **chart:** newly dated albums reach group charts (AOTY-50) ([99312a7](https://github.com/eightyeighteyes/aoty-chart-toy/commit/99312a7f426b82058556421171b5255f218d64e4))
* **chart:** newly dated albums reach group charts in the pending pass ([a2ca0ac](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a2ca0ac6e01bf01af060bfefb495dcaa8b7cb443))
* **chart:** show the root album title, not edition suffixes ([7e21a7f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/7e21a7f2a2153dcc989cf2077dbe2358aeaabf63))
* **sync:** continue a long sync in a fresh message, not a re-receive ([b7420a9](https://github.com/eightyeighteyes/aoty-chart-toy/commit/b7420a918e90e13cfa44c07399b4435b694e0a2b))
* **sync:** continue long syncs in fresh messages so they never reach the DLQ (AOTY-46) ([1dc7cae](https://github.com/eightyeighteyes/aoty-chart-toy/commit/1dc7cae48c6637fbe4c3aaaa80af990fd3ead8ee))
* **web:** group cards lead with listeners and fill dots in order, as M0 ([72b1cdc](https://github.com/eightyeighteyes/aoty-chart-toy/commit/72b1cdccf5291c3d53cd5d883bd96d3bc2e45a96))

## [1.2.0](https://github.com/eightyeighteyes/aoty-chart-toy/compare/v1.1.0...v1.2.0) (2026-11-23)


### Features

* **api:** POST sync and GET status routes ([89120f3](https://github.com/eightyeighteyes/aoty-chart-toy/commit/89120f3590ca99d3185e01f61d63e04b6a125674))
* **api:** pure core for sync requests and status ([ad0d52b](https://github.com/eightyeighteyes/aoty-chart-toy/commit/ad0d52b75efeaa984484236c3c689b862cee8951))
* **api:** status carries the first-visit cover wall and running stats ([fdd0506](https://github.com/eightyeighteyes/aoty-chart-toy/commit/fdd05064a64cd645ee69c473c36a7d4e03b8ec6b))
* **chart:** chart_plays, chart_albums and chart_hits on the users row ([d2b128f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/d2b128fe95d0572ed810ea90006455d7afef28ba))
* first-visit cover wall and progress (AOTY-24) ([840ba56](https://github.com/eightyeighteyes/aoty-chart-toy/commit/840ba56f3a5cda4fdcc97966506ae2ad9811c1a1))
* **infra:** sync cooldown, queue depth for the api, TTL on users ([aaf06b1](https://github.com/eightyeighteyes/aoty-chart-toy/commit/aaf06b1f4675c22ef065c89bd6833929ec5195ff))
* intro page and kamp endorsement chrome (AOTY-23) ([4ac0510](https://github.com/eightyeighteyes/aoty-chart-toy/commit/4ac05101073a59d2b025831b758201b7362fbdf8))
* sync on visit with a status API and updating banner (AOTY-22) ([2677b1f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/2677b1f769887ef3db2303be298bf1c3f60d621f))
* **sync:** first-visit cover wall and per-week progress with running stats ([f2abfd5](https://github.com/eightyeighteyes/aoty-chart-toy/commit/f2abfd5256ffb53ce286e257a80e8279da8642f9))
* **sync:** record the finish and live play counts for the status API ([534642f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/534642ff870789cd3fe5b5be8ec02cfe91ab8ac7))
* **tools:** preview every intro message in serve_shell ([d6cf401](https://github.com/eightyeighteyes/aoty-chart-toy/commit/d6cf40104febfb230803bf2282a8f6b3259f92b6))
* **tools:** preview first visits in serve_shell through the real status code ([77547a3](https://github.com/eightyeighteyes/aoty-chart-toy/commit/77547a3599d7aa7fa7a91cb3699745c1e038f709))
* **tools:** serve_shell --proxy sandbox ([46ff42c](https://github.com/eightyeighteyes/aoty-chart-toy/commit/46ff42ca4f299625813f8ffdf45c172c684de68c))
* **web:** first-visit cover wall and progress while a first chart is pressed ([563d755](https://github.com/eightyeighteyes/aoty-chart-toy/commit/563d755da3a23e17dee43aa17fdece943cf04106))
* **web:** intro page and the kamp endorsement bar ([a924959](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a924959fa22920732bd3c6791409f857997f2f06))
* **web:** intro page rules, tested with node --test ([2adfe8f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/2adfe8f0f050678d4c29b36dcace8e2d07e56f49))
* **web:** sync on visit with a non-blocking banner and in-place repaint ([da72538](https://github.com/eightyeighteyes/aoty-chart-toy/commit/da725383649cc50ee8c7ef3d82e1c05282b0bdac))


### Bug Fixes

* **web:** keep body from painting as one flat colour (Chrome tile seam) ([c48fbfc](https://github.com/eightyeighteyes/aoty-chart-toy/commit/c48fbfca79315f06cd33d22e0a13466e5ea85d44))
* **web:** no overscroll bounce, which showed as a colour seam in Chrome ([0dd1f81](https://github.com/eightyeighteyes/aoty-chart-toy/commit/0dd1f811b06d4780115ec2a530b44459c4e89e9d))
* **web:** paint the intro and its form so a focused field shows no seam ([6aa0290](https://github.com/eightyeighteyes/aoty-chart-toy/commit/6aa0290e846bb56ac8461b454ca9386839ed7676))
* **web:** stop waiting when a sync ends without a chart ([3764a73](https://github.com/eightyeighteyes/aoty-chart-toy/commit/3764a73097e46f0ca571db21ea81a2541fe63d99))

## [1.1.0](https://github.com/eightyeighteyes/aoty-chart-toy/compare/v1.0.0...v1.1.0) (2026-11-23)


### Features

* **api:** report the deployed SHA from /api/health ([01fad8a](https://github.com/eightyeighteyes/aoty-chart-toy/commit/01fad8a684dc683b87ae70b70e772c2f90977f0c))
* chart builder and user page (AOTY-21) ([917b92e](https://github.com/eightyeighteyes/aoty-chart-toy/commit/917b92e55f5d2dc031660ffc72bbdee0b3704784))
* **chart:** album.getInfo covers for shown albums with none ([caa7340](https://github.com/eightyeighteyes/aoty-chart-toy/commit/caa734040356908ea7a867c09302146d9386d5bb))
* **chart:** chart builder Lambda handler ([b98a1ca](https://github.com/eightyeighteyes/aoty-chart-toy/commit/b98a1ca73fcb317374b7aa492f8592114de0a486))
* **chart:** rank one user's store into chart.json ([642da94](https://github.com/eightyeighteyes/aoty-chart-toy/commit/642da944dc74c179044836619fa9324a38bef6d6))
* **ci:** deploy any branch to sandbox ([eeda30d](https://github.com/eightyeighteyes/aoty-chart-toy/commit/eeda30d151f3a7cf12e00067dc3e049937587c81))
* health endpoint reports the deployed git SHA (AOTY-35) ([f82d406](https://github.com/eightyeighteyes/aoty-chart-toy/commit/f82d4063cd3056ed4bf1cebf5386f4ecefb03f42))
* **index:** add 2026 release-group search crawler ([bf3619f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/bf3619f9ea873d0d9531a194733fefe9fd9f9903))
* **index:** add index hit-rate evaluation ([6108607](https://github.com/eightyeighteyes/aoty-chart-toy/commit/6108607976b184d988cb787fd11f8ab899bffd6a))
* **index:** add MusicBrainz JSON dump index builder ([15c827d](https://github.com/eightyeighteyes/aoty-chart-toy/commit/15c827de62ae1cb49969bebcb71942a507f13c8b))
* **index:** AOTY-13 MusicBrainz 2026 release-group index spike ([ec4a76d](https://github.com/eightyeighteyes/aoty-chart-toy/commit/ec4a76d8209c136e9e70efc7c82502b871bbd02a))
* **index:** dump-to-S3 index builder with re-check queueing ([8a5cbd0](https://github.com/eightyeighteyes/aoty-chart-toy/commit/8a5cbd092202850e5721278e0b29979509fd3c16))
* **index:** MusicBrainz release index from the JSON dump (AOTY-20) ([9eccbbb](https://github.com/eightyeighteyes/aoty-chart-toy/commit/9eccbbb8b92113489feb9858ec886978e4771ac3))
* **index:** sharded release index format and lookup ([506a358](https://github.com/eightyeighteyes/aoty-chart-toy/commit/506a358bd34e7a1494814ef24634f6d19855f091))
* **infra:** add sandbox environment root ([ef2d358](https://github.com/eightyeighteyes/aoty-chart-toy/commit/ef2d358e62674b43fc28f9e84c1767acd6018bf5))
* **infra:** chart builder function, role and invoke grants ([9f992dd](https://github.com/eightyeighteyes/aoty-chart-toy/commit/9f992dd4f70445e8ce1e0771872771eafcc1a661))
* **infra:** Fargate Spot index build on a daily schedule ([0c1eb9b](https://github.com/eightyeighteyes/aoty-chart-toy/commit/0c1eb9b85f598895e5125e65242bab6a11312eae))
* **infra:** let deploy roles manage the mb backstop schedule ([aa3fe31](https://github.com/eightyeighteyes/aoty-chart-toy/commit/aa3fe31ad6019231d6de762b1ee54f26844c5809))
* **infra:** mb reserved concurrency, invoke config and hourly schedule ([aab96d8](https://github.com/eightyeighteyes/aoty-chart-toy/commit/aab96d8456755dd39aa447aed15b31f820b31feb))
* **infra:** sandbox deploy role and tag-scoped HTTP APIs ([69e9e21](https://github.com/eightyeighteyes/aoty-chart-toy/commit/69e9e212d8b535aeedc0a4487abf01d3b8c56550))
* **infra:** sync queue event source mapping ([0818a25](https://github.com/eightyeighteyes/aoty-chart-toy/commit/0818a2520a85393f2e834abe398462a708627a51))
* **lambdas:** Last.fm album track count ([a5e4575](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a5e4575f37bc9a3419961828c61111b785cd3ea3))
* **lambdas:** standard-library MusicBrainz client with a deadline ([6f9c61c](https://github.com/eightyeighteyes/aoty-chart-toy/commit/6f9c61c7b609898fccccc01ce64ca679560f847a))
* **mb:** MusicBrainz lane, single-client release-year resolver (AOTY-19) ([8e4f821](https://github.com/eightyeighteyes/aoty-chart-toy/commit/8e4f821cbe32d1752839b1f010fa89f2a5cbfcd0))
* **mb:** poke the chart builder as albums are written ([b5b9013](https://github.com/eightyeighteyes/aoty-chart-toy/commit/b5b90134f4741c81461cef66a656f7e2e1bdf534))
* **mb:** queue-draining handler ([a3281b5](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a3281b539d8029949e9b8edd42f029ea64a6a844))
* **mb:** resolve years from the release index first ([04c90dc](https://github.com/eightyeighteyes/aoty-chart-toy/commit/04c90dca0309a46ad88b95fab2446b3d14b49c31))
* **mb:** resolver core ([f237647](https://github.com/eightyeighteyes/aoty-chart-toy/commit/f2376475daab709d2c5681c41c8aba443f41475f))
* **packaging:** stamp each zip with its git SHA ([4659d4f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/4659d4ffa2b05365252aa9585441dfa0d59301a7))
* sandbox environment for testing a branch before merge (AOTY-33) ([2f1f988](https://github.com/eightyeighteyes/aoty-chart-toy/commit/2f1f988844e5b6b5e8195881ba4c896788ec6c7b))
* **scripts:** sandbox reset script ([df0238f](https://github.com/eightyeighteyes/aoty-chart-toy/commit/df0238f48bb70b38e398660c3c6a8a54529deab8))
* **sync:** Last.fm client and pure sync core ([876b12b](https://github.com/eightyeighteyes/aoty-chart-toy/commit/876b12b9c602afaade843bf06c367335fa1c9f72))
* **sync:** Last.fm sync worker (AOTY-18) ([de8e21e](https://github.com/eightyeighteyes/aoty-chart-toy/commit/de8e21efd7d107d10c4b4e6f74d98e28c7a7747d))
* **sync:** start the chart build and record Last.fm's name casing ([b6e1cf2](https://github.com/eightyeighteyes/aoty-chart-toy/commit/b6e1cf2f7cd85170361f110bd3ae13ef95220b81))
* **sync:** sync worker handler ([75803e1](https://github.com/eightyeighteyes/aoty-chart-toy/commit/75803e11db36eca0de76ce2b4430a30fa23e836e))
* **tools:** chart_check, the AOTY-21 acceptance diff ([6f004c4](https://github.com/eightyeighteyes/aoty-chart-toy/commit/6f004c4782110721ab6ee679d336dfbdac7566fb))
* **tools:** mb lane parity check against M0's caches ([33a7fed](https://github.com/eightyeighteyes/aoty-chart-toy/commit/33a7fedd0a3f3a6cd7c0a5a7bd311f4577d7f4e5))
* **tools:** score the sharded index against M0 ([bf8876b](https://github.com/eightyeighteyes/aoty-chart-toy/commit/bf8876bfc91a477403022a793096fd980de68c66))
* **tools:** sync_check acceptance tool ([c65371e](https://github.com/eightyeighteyes/aoty-chart-toy/commit/c65371e050fc24cd33d57613224429a7065607ab))
* **web:** user page shell ported from M0's renderer ([20c8174](https://github.com/eightyeighteyes/aoty-chart-toy/commit/20c817464a79a3e2d6d43aee918e4e7654f77904))


### Bug Fixes

* **chart:** serve Last.fm covers from the host kamp.fm's CSP allows ([4ea0d7c](https://github.com/eightyeighteyes/aoty-chart-toy/commit/4ea0d7cd67abe03602c6aa74d883ccf361a56571))
* **index:** size the S3 connection pool to the upload threads ([677b965](https://github.com/eightyeighteyes/aoty-chart-toy/commit/677b965f4cd3f1f2cdeec7ca70fa9094a1bd59f6))
* **infra:** create the ECS service-linked role in global ([e6b3210](https://github.com/eightyeighteyes/aoty-chart-toy/commit/e6b32102b3cf32bbd15d0d17eee2907362907949))
* **infra:** let deploy roles tag event source mappings ([94a378e](https://github.com/eightyeighteyes/aoty-chart-toy/commit/94a378e9e81c3c7383c5d93e1d839a5593912bec))
* **infra:** let deploy roles tag event source mappings ([2b4b094](https://github.com/eightyeighteyes/aoty-chart-toy/commit/2b4b094a84938314dd99a2d5ea9333c333d13878))
* **mb:** fill each batch despite short SQS receives ([c928a46](https://github.com/eightyeighteyes/aoty-chart-toy/commit/c928a46dfb5c8841f77a55e4c4b44f14902fc3ea))
* **sync:** key punctuation-only albums and retry failures quickly ([c0dea13](https://github.com/eightyeighteyes/aoty-chart-toy/commit/c0dea1388da7bf2bbcae5954ff3e694a797612de))
* **sync:** key punctuation-only albums and retry failures quickly ([448f093](https://github.com/eightyeighteyes/aoty-chart-toy/commit/448f093a3492847cb98c6d848b975bb230c48296))
* **tools:** preview CSP allows archive.org, as kamp.fm will ([a8e549a](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a8e549a595ee28c07dc931e42f94d50d588ab37f))

## 1.0.0 (2026-11-22)


### Features

* add Lambda sources and a reproducible arm64 packager ([114849d](https://github.com/eightyeighteyes/aoty-chart-toy/commit/114849d78bef7764dc792ce77a3f51a866b8cee8))
* **infra:** let the deploy roles invalidate their shell on kamp.fm ([a49c6b5](https://github.com/eightyeighteyes/aoty-chart-toy/commit/a49c6b5e0038bb911b53ae378c913a36f4a86cf7))
