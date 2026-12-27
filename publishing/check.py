"""Offline checks for AVera publication material. No remote actions or account access."""

from __future__ import annotations

import argparse
import hashlib
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
import re
import shutil
import sys
import zipfile
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "showcase"
PAGES = ("index", "features", "experience", "guide", "help", "release", "404")
# Approval applies to individual files. Do not bulk-update these values on a directory.
ART = {
    "radar-pills-mobile.png": "b658dbb4f19b58872b11927e79b34b342b58a78d7e939fbd0c9591ae7d931969",
    "gallery-filters-mobile.png": "67225493aadff9b1f415df1400d70f16a0a07c5517b247dd4e732c915720aeea",
    "today-picks-mobile.png": "8bbabbe12bf1540a5e39e85fa06debeb398181512308f472c04ca98c32a0e808",
    "today-picks.png": "8f8102cab9e71804c1d6bbdb24961506003ed05599df1706495103027db3c8b1",
    "radar-pills.png": "c25f6d4328c9222e73ff86eda38c15e45a20de6d2b18756ac790e8baf832a0c7",
    "gallery-filters.png": "e0d33831134935f55c639519ad50d335ecbb012d87aeed11ca38877ab18e955a",
    "guide-55.webp": "d4aa7dd4c1f340ce115a511a2b5acd4b5a34d5b4f8afb0af4b2d6c4707a32923",
    "guide-56.webp": "949d774adf11110093ef771efa43f746ac77a8765351b212839edcc659e9c18b",
    "guide-57.webp": "96f871c05f9279003fc388a67ee5a82df224328b7d9d8c3c8b91039e21413265",
    "guide-67.webp": "5bde03e97783faaa322b7d241dcff123a0f433143ec2bc58ecedf5f6477fc9ce",
    "guide-12.webp": "4f07a6200e5b283fbdbcb99e702e28008ae6e2273493feb6735dbbb14ae3c984",
    "guide-14.webp": "100a0ac91b0e703cfd724ab6e309bb69bffb0ce1ea831b06484356fa8a4ec44c",
    "guide-69.webp": "674e19ca8048380ddd35824bfbd4f239142837f863f4548af6cb5a200d6d9839",
    "guide-72.webp": "57a38c958fc35202fe38379127fb51a9be65dcd2699a12801ca0f842734248f8",
    "guide-74.webp": "73323648e2350ae33b8e3eb679a61869c90ec3c072355fcac031d2416443d3cb",
    "guide-70.webp": "3ea5694cfe8772b31688d4bf838da6153afcbd9b89b5d147838773308c6a9014",
    "guide-77.webp": "04e25c9bf1e67c87ea0d562117245b78336947a95958398c2f1ab512955204a8",
    "guide-15.webp": "59d6decc0672e29f066127069945b0f0bbe507279b68a1997a6ddba4d82902b2",
    "guide-16.webp": "aa10c3c7c5d1d3156ac438ccccf26ecd1f3c5025af19ea34da4bde3bfffd96fd",
    "guide-17.webp": "22b3445d20bce031c92e20f29b1f1f190e85bf242a0fc09e5e60fe6b4b7cb953",
    "guide-53.webp": "3009026b6263c652e94009b634660ddcec2d10bd633245a31b39874a557c8ba2",
    "guide-54.webp": "4d56e91f04ede79cc518101925323f758ec1d320da0f813c8f22bdb87d4540f0",
    "guide-58.webp": "d7f44be5810e4efe645c5bd063fd4ea37af55110d54adaedeff46363deece161",
    "guide-59.webp": "946b1aab613aea6241493385a1fa7338e9090f2087cb9f4520d7d6619c9be819",
    "guide-60.webp": "32e25cfacd959c6d45477905e09259d8552b468ce61d0a50e035193b25d64e3a",
    "guide-39.webp": "48cfcc1801430f5e178f47a285ec50af63f58db345363328adaf7f94515d0de1",
    "guide-42.webp": "cf40767e4e6c110765e06c4d51b801fcf7951fe00285df9d70afa7a21d94f579",
    "guide-43.webp": "cd1571e0ae4f4998c74b37f2c51556f6c11c9fc71ad1dca5ecb10a2b0b2d27eb",
    "guide-75.webp": "7172e2a5fa45c25922069c0520e0b65212558449293a0dae4a0a6cdd34b1dffa",
    "guide-35.webp": "08f742ac7bbfb72c4ff5315e781f1cdd2cd4d94e99b6f72d7151be8f0f520f06",
    "guide-36.webp": "130aa80a74ce353218bff7f9b727aacff72b8f271a7d7287de36e89bc3bca859",
    "guide-37.webp": "10d4135c5618fcd98476c6bd895c26ec781d0a81327e64b571ebc4a28774920a",
    "guide-38.webp": "ba1b2638af6b18351c0fe3559056fa3fb0b8f76d6f3e24ae588e240290e3ce48",
    "guide-33.webp": "99581b20b0851989fb3cd95c5532f1971ef3f31e276447c3a26c5b9ff795c5cb",
    "guide-34.webp": "35811156cd0ed6f1b09001994f3b78fd11417d7e2f20f8ed50cf328302f1a244",
    "guide-66.webp": "09c08dc3a37e3d5877f0333fc83c5216b156c547daa87fa1e4abb81b8640787b",
    "guide-73.webp": "d66694f6e330fcc355d211b5464f2ed8a9f9294e7857fd62681c16da588b3096",
    "guide-21.webp": "2befac7088872cc1bad6f1f4b90e3bd1dd12d8e1492b5c0232b8d41350f42a18",
    "guide-31.webp": "e38ac7af0421bb788492c52d59017db5f88221f244f97aa460be6d223cf970ba",
    "guide-32.webp": "9fa64afc34775c44e7c2a0ceaa5010088e74d345d179b3aff0393c16ee9b497f",
    "guide-63.webp": "3968e4c2785b99125e189f420436444c22c1749f4ccea63f66f115316e4754de",
    "guide-05.webp": "b23a07b8b3938249a359ed52ebc8d30a04abd2994423eaecf7626b9dff49cdd5",
    "guide-40.webp": "1dabe96dced67edf2ac43a3edefa14468cee90c219f0c6b8d36cc4dcef144edc",
    "guide-41.webp": "d84f03d347960e1c7dcd343b25a38c4db8b898f0b9ddc8072b266a4a7e29a281",
    "guide-61.webp": "373e8412b97673915d522224a583b1efec4227ec18d100f96c9ceec314d6d73d",
    "guide-78.webp": "a79854fd30c4817fa67b41fb45fb569c2110cc57d97d0be333d353145abbe924",
    "guide-27.webp": "d74840953fbb649a35e3b25667afa89b11911aa6682c6d66b979f8852c692b29",
    "guide-28.webp": "ff482596a3bafc86ddbfc9529d4b85b471bc4f583b162dd28636ec15f41cc794",
    "guide-29.webp": "e9b60f37ef450b703d0f361a33a12b8bf5bafb797e4c5a342c2cf1f042d358c0",
    "guide-30.webp": "478cfc354890018b5ac07318bd7d208a521a16f3636526b61538a91bc2673bcc",
    "guide-76.webp": "7ad227d6633b10b4f86178c4c5577824e56aa5e258ddf1a9cc0c3170f679bba5",
    "guide-44.webp": "d8f6915097cf93ac6fd03dad47f515b89c3f364c3911f64248b31a6ba885be27",
    "guide-45.webp": "39dd12d3b904186da095921d0dc529093705433b0faa1d307899baac6ac552a9",
    "guide-46.webp": "c13319dd22b6f689b9a13534cc7936afa0e3662bb19efc49f3fb547892f8b4d5",
    "guide-47.webp": "810658b962f6ffad0c480b1682fc0d90624d335e42fc63bd5c744d62cfabef92",
    "guide-48.webp": "1a70825750f802dc1e3f4707b6ee3cad29eb81e1c759f538b353fd3a448d9d85",
    "guide-49.webp": "0bc937b107b8ebcaa0f8ce6fbd9cdd9d025430fbc1dd9440d130a4ab5ef201d0",
    "guide-68.webp": "5bdbfcaaceb0f0e5bf82cabc349dd9a68b39e7d50dd991c961bba294d4ce101e",
    "guide-79.webp": "00d07c52dddc1423ec1305f4f1c46ab5b7df2fa5965e9dee17a148bef20a1180",
    "guide-80.webp": "ae59b944b1a5293d40891befb90d95a1ddbe74d340f4c1a5634c9c02f511defe",
    "guide-82.webp": "6afd3f2b24cd16457f1145229a1a9d2e700bfa33d5bc1d2968f1cb69ae9ba5b4",
    "guide-83.webp": "3d3d7cd27a5b5795ef39d5306d3c9d8712cc9bf49302496f403f72e084a4b809",
    "guide-84.webp": "d2d19a85c33c9b8f5698238e00078ace57b2c946859e9e15750e0aeea35f0693",
    "guide-85.webp": "ae7d40c9e1c0888618f3cca84bded8215fd0abec68478d00d0cee47b06b46b9e",
    "guide-86.webp": "cdebbc8a0dffcb7360fe1174527d437481ccc6e25b6f8151f9e044cb391418dd",
    "guide-50.webp": "a2e1f18d780b07c1d04926d051029c2642ffd729104f45efda2a787e3e461d61",
    "guide-51.webp": "13a0949cd1fece83d73bb171b68d04283342502a02ca8fd7e3925094f2737b22",
    "guide-52.webp": "3a32bf1fe805d0f32853cf9dd25664f42e6345b8d69045dfa8f3dc6c9cfa480f",
    "guide-62.webp": "1b62f21d7d240b47be475c7c7a43910dde6d7931dba441f795521e26dd445c1c",
    "guide-65.webp": "cbaa3fbe4c5528059ebc064ec061a4951cdf5cf85de2c2cac0907234426a051f",
    "guide-25.webp": "950986cca7c637084d4bd2695f62a90b041d98a39b913065d62c91286f239570",
    "guide-26.webp": "45e6bae638ff78a468aa0724c1b6888593ee352036a12cbc3b56b5b10a058f62",
    "guide-18.webp": "7c917c72385daf42283ee1e13cb9ceb7948b2dacd2f078896b6d495d73088cf4",
    "guide-19.webp": "fe7a5c88cabf97e3fc2e50d7fb9b351c6081d8c2d1d1e1229d4a86d21a03038f",
    "guide-20.webp": "590e21b7aced8f0aa36f32da1979ecbba6b8188eef7be8121d32697340939736",
    "guide-22.webp": "f995357c2294d39b321e27a7f5d4b4b720675db7e317b0754fe234857c428a19",
    "guide-23.webp": "da4d03b68fd9f67cbb5a51bd6d881a371374f45052de1aebf4383d6b7345c2b1",
    "guide-24.webp": "69d9a27d167699320af6615a995113a3c83c542156f40c29744bd168f30609dc",
    "guide-64.webp": "f3735a3145f073a0094d2d6dfbf84f8b637230ac3d87b495c0a9e829ccbf2a36",
    "guide-waiting.webp": "0f480cc534f0366ab1dd7a55c541c9ad34aaad2904c1adece66492785e656351",
    "guide-bookmark.webp": "d1f33866e334dcb70923b429050b10158243822d8f3c4f70ba9cf0efef50b80c",
    "guide-rename.webp": "f2bcbc413ac614d9ed5de3fb5a0c5e8791df66e1d934b9c20925a2a7572d84dc",
    "guide-actor-gaps.webp": "d5cf9c8a0f0d6d25b756e9f2d8b7b81f790a9cbb598975b242dedaa0a49809eb",
    "guide-series.webp": "9ce40e58baf42a6be7ed236d21ad5aed5181f61e9464d5c7e72a162bc3e6befb",
    "guide-paste.webp": "47fe0d9252630d32e5cbc64ecac1e11042434cb3c7449376ee13d0ff4fb3dd7e",
    "guide-number.webp": "278445e176dff7fef7cbd8531645b0ca047cb95865aff4fb25963ca0edc681b0",
    "guide-fields.webp": "7fe52b964df036f6426e5c5a5711d5b717c9c3f03d3a551e915c3500801c7d55",
    # Product films, README rendition, real filter capture and small banner previews.
    "premiere.webp": "0dc64ba262593ac70b17446ad0d779d64acce31abc8e22c76f90032468fd9572",
    "trailer.webp": "c9e9c7e955793b26c8a7624e81e08d0a7154fd3919231f6e529f80cb7a5ef9cf",
    "avera-preview.webp": "197852db7b68879182ff95a18e3dfecf50c3917ca9563514cdd563a88ab91988",
    "joint-filter.webp": "2450662e6d6d7124f0d9d872d34c8c3e535530238d54a523f2bd4d187a9af256",
    "guide-versions.webp": "9e4953dfbd52d00ce329a2c39fd58c470f4d72ccc8594537d998f91faf9af7a8",
    "banner-play-14.webp": "225be42dc95d8b7f649d54072eb070c575c714e12d82969bbd264b341e2d61d6",
    "banner-novel.webp": "f47c277a71313e88b7696141eccea35843d771aa8337dda5d5985ea30044a232",
    "avera.png": "2a50273741529ff695025fac22015a53585b221491f00e5791cff88d4ea44110",
    "debut.webp": "a0f425114f62948f8caadbc5560f82a0f85467ba075c4601df4b50397f996f1b",
    "glance.webp": "137f020ad1f3dbb524f4a3632c482213861ec64a76849ef2710f1e26973f5a90",
    "campus.webp": "12f6dfb9f9898538e38935eca3d844e462fb688e1f4f4018558ce732a72bcb7b",
    "screening.webp": "e96e6e047b43a0e80ad3b1ab78aa1f7c5bdc1ed2aabd037b02fdd59f4bc06203",
    "social.jpg": "97ba64e2130ec738e268add1ba1ec0532c4f5e30be4326c3a192a78aed40d784",
    "record.png": "beffaa858e0327bce6ccbedecf812192e45733236f6ee842f5d413c2e89da8ff",
    "scene.png": "8eab4d50fe3635f6c95203ad8467fa18eec0a1cc242eb917a956e05d36ab77f1",
    "novel.png": "b9476bd563849670c8f32784d264ddead49f85ae5edc192187cdaf1110797046",
    "archive.webp": "9b29ccab63eb7edb60de07f3950d42ae1fa4a8ab160cc3a57e0c85b9798606d2",
    "login.png": "56dc052ad28b5d2fefb867fb9e6442c25da788b45a91a37dd36f6d08161d8bb1",
    "library.png": "e71dcf445a32a18d790027658bb908ffbb67e8496a8a4377f7ff283cb327598a",
    "filters.png": "9bffb8a9a8898c0ec5e5a6b98bfb93ecbd0dbc8a76056b97402b3aca247835b5",
    "group.png": "08cd0fb9f791cb1056e84db075aca4a4949f48a5f0ab760b667563e46135832b",
    "group-detail.png": "3ce1aeb91ae8102c8053e6977def58369ffe094b2b539132b3096e3127a0045d",
    "memory.png": "b21c5d8bfa426b16897810bf3b3a7f3b138161ba447512bfb149efbab42eb096",
    "radar.png": "dc39f5ddf0f7454cce0050b3ba7d386df0bba3aceec7da59702a21a7f9b8dac6",
    "actor-photos-mobile.png": "af61e0ce19412d1eea64210f5577e1f32a449ea60b5872078241d8f9f62ea638",
    "actor-photos.png": "63dbde31494f83548f59923af785dafcb89c89072e71ef9a373245b848e6d7b3",
    "actor-stills-mobile.png": "b3bad5fbc6e22f80d909026823481df1dcb68a11d46f42aa99cd530973c7f902",
    "actor-stills.png": "cceede36fdf5f458b1c4b36e6b4c9a439d732694bf456caada6251de9d2d77e1",
    "search-any-mobile.png": "8938678c4d6df8dacb6047d6a18313e4656ff4deb94960b55d1a432d9806f21e",
    "search-any.png": "f4403c49a69c037ba1b6c8a2750e95497158248e382483f96b79abf82f7f0843",
    "search-mobile.png": "ec6c63fe25364a3ec38e390d6ceaf5146812cbc270cb6c460cae92672944f71d",
    "search-relaxed-mobile.png": "e6c6dd2d138b2aa1488fd213baa7ebb32c363ad8fac9d362c52c3874aca0e733",
    "search-relaxed.png": "eabe78c4d1acaab79ac4bfdc0d4c3227385dbc9011f60b58589293b5f2982320",
    "search-speech-mobile.png": "04aa52352f9f3295f5d819cb265add103d96a70432bb6eccccca8a7a0176d609",
    "search-speech.png": "2177d0aca6d94d637998343969f0f74b3553591cbd359f7ddfc3901ded12daee",
    "search-words-mobile.png": "d35bcdaa5fcc9285866b7b9af584f1855100efa520e2513951ece56e930a5232",
    "search-words.png": "5c638ba0c690b1f90e85a05514ab81d3f90c75ba09f012bbaa039a3836fc3678",
    "search.png": "1d81fca207c234835512c86da33fbd4e16f81c14b31a5daac9265c6387c90adb",
    "shortcuts.png": "9e434da66f31201effe63440b797e6891ab97235ad872e16c03e78674f38979d",
    "themes.png": "d2417e2dbc1225dc63b40f2aaff60ed28a9a48ec650e8bbc30cd12b673a8e513",
    # Selected NAS views. The narrow-screen files were captured separately.
    "auto-subtitle.png": "9f9392ce0c56f284486e9245296d7a2bccb50b0c18feaa65b376c1bda876afe5",
    "blind-actor.png": "44c4dc9aaa84414a7081664a25d24b5a333e465a8f6edb8f327af6eb524f0a76",
    "career-mobile.png": "86d0fd2b3190e20a04b5065a094d614216f6c0477f087d17a7f39d9b6e9ce92d",
    "career-rich.png": "064184277b15839940408e2c4ee68f1c72c4e288f57ab96044351ee79fb866c2",
    "caretaker-mobile.png": "ffe0e0de9caef84d90c9ed4732bef4e50b02127582be92131b1874ccdbb53cd7",
    "caretaker.png": "e894a3295ea9df2b629d968f43afeb09f1b57bc85a08853d026f1ac96a8085a8",
    "catalogue-only.png": "96c50f336292a81d98b3bca1941230e806c299a681a58e3eb6a22d5f095f72a7",
    "channels.png": "c4cd077b81b180f94fbc8c56d768929e3db82c470fec311119c7066de00a28cc",
    "daily-proof.png": "fc29607ec011b2bd6a84a9aed8a8a8e4344e60045d3259686184986d46fb1b91",
    "daily-title.png": "40dcfa35011ae14ec1d4a1890a1b3dbca5beb796be807de5865be547a79d75c6",
    "dialogue-mobile.png": "8595b5252bce28a2521cebe4d7bf7a699a7ee77949ce7f1eeaf341b540edf0c0",
    "dialogue.png": "773f68f9171590c99845f3b50757403c3d9d7763559d6e7d73c1a1c6735ee8c0",
    "files-mobile.png": "5bd854d75121d8cc80c310ceed368cdf1d94db9f14a96f4d552b34485ab2590b",
    "files.png": "0f2b1ee337b870ecd4dda310d2d1ab498d67bb8d493868318e0f7e0fbcba8c96",
    "filters-mobile.png": "8526089ddffa7a9b1ae239616664d560d1dbbdfdae45bb3036cf096ab8b77489",
    "highlights.png": "94e506f8fa03273651c116e4618573a5edd9ff4b5b33e0709466f466bdea08cc",
    "hub-mobile.png": "eb9eba3d309cf14461601c96d62ae77e07a37f8483b0b2f7b5030688a22d5a11",
    "hub-types.png": "8397c199e59a1c37cd6c17dd786f00810c4c158de1c6e6f23d63755e89c49313",
    "intake-mobile.png": "d310911f8dc617bdf4dade708db4d6c1e8cf6336b0a3bcfd9de93d18db2c3977",
    "jot.png": "6b7f787e2e6c74268f58410bec9703f4027c8b117124ede4f3397392eb10ee03",
    "more-filters.png": "422966f5550b7e01c36ab90dabf1a2d5f83ac6c2d9ec7cd44a584f45c58485ec",
    "outfits-mobile.png": "6d0cb403b0298ebdc859696743d60f56e90938342d9e38850f41e61f77b4b0df",
    "outfits.png": "85fdbc7df7290c17ba9dedb91a410ffb75fb8fc5e6337b6bfcaf31cc44df3b6b",
    "paired-mobile.png": "c4f6b353260d016da633d7a6b8adb2dc8e8994b828af1e8b23dc9f0c795ff601",
    "paired.png": "ae180386e38f66e569d147b1b8dd4b180d384115e7d216c862f24b4cb4d57111",
    "partners-mobile.png": "9b013dd4c0d388e19de2e6c30e1b73a6d3376ad0bc5cf05717163bb50f986bf1",
    "partners.png": "92398b84168c50773d2eb88a647c75cfddfd6b9550051b5acd85661e4394ec81",
    "pick-version.png": "8fb9489ccbc08d3c1997fcb5b3acaaec076cd0b38fc46afac887b48f571fcd72",
    "play-14.png": "8ca5ea57fda3d980ef8919a67903138e61e3346ce8526dd79555b3097c9627f3",
    "plot.png": "167c75bba509b1083c1382a36ba3b0dba9171ce207f013926e7bb8463104eebc",
    "portrait-mobile.png": "53cbd8504d01cb046fd0d2ae0476696fa2096313bc4189563e7b043ffc74f0ce",
    "portrait-safe.png": "4e435d7308e8a22f1ff4fd2ca0cbf22b3d9860d4440ea2dd51fb295e129ba1bc",
    "score.png": "5edd1a4032a8929fb6b919d37eb1a7e4be866c2ddc0398e1f710d4c7a8ee33e6",
    "shorts.png": "3553b4ad3f70b5989c3c295ff76c7ef4d47fd608f589fc42a9dd01454e7e0d74",
    "similar-choice.png": "de15f8da91b674ea246325b4a0aa150cf64ef75c3ba122d922c0af4c72ea634a",
    "similar-results.png": "413de3cd2f6ba4195a627235ba0d3c1191d39d92af01abb7b08706b67dd1885a",
    "source-intake.png": "f4cf7d6e983a788eb158ae9ff6bfad776b76d04c33b94ccdb9b1ecb72a8142c5",
    "source-only.png": "2903a89cd6f6d1f1b5a0fa72c247cac8ef0cd994f251a43f9dc45fde6a13838e",
    "source-tabs.png": "ae8e6194cdde215b5ed736dd43853fb6e55d970763f6f98b7853d29fddaaa3ba",
    "subscribe-mobile.png": "df1368729c24af714a1bd397ec418a1fa928a69d850bc8c89f936794177497b3",
    "subscribe.png": "5de3c20b609e843b95afb1e46f9c2a575892c339bac8b6546a32617f5b934cc9",
    "subtitles.png": "11f74cea7b02157f385d0011e8b3878563f55fc003dd18d774e71b75853ab5f2",
    "taste-mobile.png": "c05b38b0fda8c570b6a85abb4661af09a9334c79864bbcc588a83bdb0f42f88f",
    "taste.png": "f20fd6df7a56e0fa6bbba8008a0804da5168dcd81421321960b7d6569178e7e3",
    "tonight-mobile.png": "559e78cd9a195402e2b3012c0df54f21d19b5823effe1474cd2160b5308fabbb",
    "tonight-samples.png": "380859ed6a4ec3e78fe2f0bea1ed071a794c0ed425d68345cf55d97043048003",
    "track-mobile.png": "8b768c478a6464843c7ccc2c10adcc2489fafa240500cf8493bca07f4bcba67e",
    "track-nav.png": "311dcd59e29b53256b9da15fa9d6192b94ef78866416c63c27572d9dd3e44d47",
    "version-mobile.png": "686c02518780b11d9c49b201d3d501493e78e2d2967e6a3985ba767de8df85f0",
    "waiting.png": "ead87fc22b4ed3158e569bd7f3ba8edcf71cf789aa9f758025d85516e9b939a0",
    # NAS Web connection settings. Crops exclude endpoints, credentials and account identifiers.
    "mcp-entry.png": "e71d2f3adba55d3d74af59bf4d864b3aca1fbb15e374893aa7aa1bff80f35c73",
    "mcp-grants.png": "33d895eb357e7d789a04fbeeaad3a1d2cbd6912e71dd219fbd7825bbd5e4e57b",
    "mcp-mobile.png": "c9e3a10a3c91726522f8566d0e19f8d32ac456ec41a08a0ff3c46901e8caebd4",
    # 2026-12-18 NAS Web additions: companion reader (IPX-643 00:15, title blurred, off-site watermark covered),
    # in-player subtitle translation drawer crop, and admin overview crop (excluding top bar account & private plugin row).
    "companion-novel.png": "e222ee176047603920976000091cea039910a585674b5573a94a5fe34fdf40b8",
    "sub-translate.png": "89caa076b0b10ac501e36ad7a80d36f609253b17fd7f595b16415e300ec805a9",
    "admin-overview.png": "7b9eb771005bd3207cc7bd602403564b530147bd59778a5fcf241b38ae43bc14",
}
# Reviewed product films, feature demos and excerpts. Publication rights are a separate launch check.
CLIPS = {
    "guide-55.mp4": "3f0d2cbfafcdb48a85d2ff32ed37d5a49ada96ae974328e6dd2986f21a3ced17",
    "guide-56.mp4": "ccfa454f1efb908d2e16e4415937462510f10323ecd5cf9458044930d41812ad",
    "guide-57.mp4": "38c30f2363b0b77badbbcc318f5be1c21d3113b62da127e64405da3278441e95",
    "guide-67.mp4": "f9a728a56bd2f94b98d7d26ca772b48bb3d37710d912ea691dd0718bc6ab79a0",
    "guide-12.mp4": "10940c5e7bdc01d3e82c8667fde0607b5270405f3c1016a2bed8b294ef2e1a84",
    "guide-14.mp4": "2628cbc188f47d3aae3dec349b70b49e6e8df9cc3771b849eb052866995a3d80",
    "guide-69.mp4": "11470eee1a7372a28480ccba8490f44a2acf1cca4850949261497f4b80c3419a",
    "guide-72.mp4": "46902c5b58a6283bbbb8e776a0ddab83471dee86ac98d378d58042ec8aafba0a",
    "guide-74.mp4": "5c5f637ff2c52880530e0f2d917bf1d34ce4ca5af75c1bf15995fa8eddffbf87",
    "guide-70.mp4": "32bc9e13792e58a99149ebdd20c5d39b0c3c28e1066e6ad0e17e4ed31b8aa491",
    "guide-77.mp4": "7b1b697849883e3aa05d6e4d1dcdf52de379656d0b64116f6e3093bd9036e9e5",
    "guide-15.mp4": "0c7de040b41521c82761feec5de07e8cc3befffcc85768ecf09c38c7d11868a8",
    "guide-16.mp4": "d03507ca77a94e8f36a17862c96c42f91a34e132dad993bd3ea03979c72624fc",
    "guide-17.mp4": "0a9d0c9e897ddf220bc0aadac942376f817107fdd85827178a1790076021794b",
    "guide-53.mp4": "d9035dc4e13c3223611811c852694717952f0c87bb22e4de07d29589af243a80",
    "guide-54.mp4": "b72b403c25e4b8ce4b323bd8cb090fe85f12fcd482bde3968289ee4d90ebfd0d",
    "guide-58.mp4": "d64a71424cd8598b7af109a6d98ac4151153850c509be51e9e5766dd205376aa",
    "guide-59.mp4": "f2d04ed1726ce9a54583a91e02fd0c91964f54ab8442f16e1b58a272791c1141",
    "guide-60.mp4": "e9d80b95d28348ec3bf94ddd0777e66a3101b68a078841ae2733d0c8489d4f36",
    "guide-39.mp4": "c80799433a1a68b8d825c0b5cfe69518f1c22c3fdb94ee50e9ad6c5c8c943962",
    "guide-42.mp4": "d475bb7f7b63f970c0bc544ff009e061362b053c544f0f942bd7c5fd43a27b16",
    "guide-43.mp4": "1da7ecaa9b32bc849e09c18f2bc36128c80351e281010bbe37f86da8d700500b",
    "guide-75.mp4": "a5ea78d3d68500360b00430fd832e5c72c0e556e261d64a9508d61fe2102c80f",
    "guide-35.mp4": "0a32498672b4394e1a72fc090b04c4561eeccf9bd6c2220dbba15a606c911d2c",
    "guide-36.mp4": "e1a359d3615cfd263dc067760658d83322eedfbec1c18dce811a29227498a2e3",
    "guide-37.mp4": "8f020ebfa6a0b2f7ea4dfcc13d9c9728ca9a03fdbe6d242c996fc749765418b4",
    "guide-38.mp4": "c1d32ff5a3a3af3acf016b4a73e5216c0d85d49d360c47bf37c4538d4727bc07",
    "guide-33.mp4": "5906d0f0f54435fdb4bf326e88bc4924c750c62dba7929de2c3c8a2fc1ed6bfb",
    "guide-34.mp4": "62b5ac53589921bee9badc9d0cea0b49b6f18f350c7f19c1fee980bb41cc427d",
    "guide-66.mp4": "f89bd3835c140fbacba16f8944a1b6cd64f9147f9c701b0555e59af15142b9e2",
    "guide-73.mp4": "cda0e9a17b743a68c116933794f590b6c47d75f5dfaf5293fd8e4b565283cbbc",
    "guide-21.mp4": "c68ad66a964efae22ac44da9d03bd62072c1915ee07c54bd48d6a83de6ecba8c",
    "guide-31.mp4": "5bc36ac4f10422f93b3b8d678bb1ead2fa6dc8ae0f860d5b62bc41e285806880",
    "guide-32.mp4": "52444fed5980495262c91b2b9f4c54609f3dc88b4ef915894e73d7b9ccfb652b",
    "guide-63.mp4": "87a57b2a331b2359b0015afcd8c715435f57392ffd19af269eced9fbd089df78",
    "guide-05.mp4": "21477263efac5428b39bedfe7d8b2501a1cf73fcc2819971bb99e11b37b049b7",
    "guide-40.mp4": "d01992557c11d8344ee8c425d5cf88a9e1e1e7cfe34c18131ec3cf33d3f037a5",
    "guide-41.mp4": "2f1f01400cbda0a121578c01a4e45f21e0645dcb63a978669085efc22bb41e4c",
    "guide-61.mp4": "35e1bb06aeb06d464365c9f17bbd0eb5962172c1272471dc91206985e1a456dd",
    "guide-78.mp4": "6a9e456a2004fe3fe0c84cd18b1bf5f05f3bbc02d1a036a07f3a8532b97c462d",
    "guide-27.mp4": "f1b76516349f8bcb42c9a25e9635187124f09a6135143d68401bb20b67f7bdfb",
    "guide-28.mp4": "76898382fda85b6bf67c5da4a204390434c7c2cee5915380a29eb298e01cffee",
    "guide-29.mp4": "c26810600acec839203991f754a9858e1b98455794f32f27fd928721a1db0961",
    "guide-30.mp4": "ea98c6b3b99fcb776289f89572fb2d6e4be2c4dcc9f1f25cb686a1064d5653f1",
    "guide-76.mp4": "129dc6083c692fb73476109a7ddde5580ef9e2219f31da83dea9f9d6d3c7a46a",
    "guide-44.mp4": "55011de496300ee9c81306b240bea37eab270b2c497f25017d77e2e7c5a16e46",
    "guide-45.mp4": "d31c9e1745c2b7ba244a2e9b9cb53baea784894b2e93db90a77ae34d542e068c",
    "guide-46.mp4": "7a5ac7f6d339c8e60acec90f15b2a7fc8d5afd91f5afdb256a776284deac3d94",
    "guide-47.mp4": "1ed32bb7987c0fefe1608e4517d8a1e9e3011b6d56d1f512699f0ddfd86bdbed",
    "guide-48.mp4": "0079f8cdda724947f2a0a37fee8d6c55e39d221de79693d7c0e438b35c73c537",
    "guide-49.mp4": "d63ba051050e3f43901e3122a0cc025fb1b1d8bcc04280abee6de865ba66b08b",
    "guide-68.mp4": "aabe2c706aad1fd86c78c2b6246d806b3761bb75729f3a0236a84c227e0bef84",
    "guide-79.mp4": "8a61be6354d40b09421151ca347cc14e113d4d03a09a55da14375f256e60c3de",
    "guide-80.mp4": "0ffed15476f11f99f6ea0f48eec936ae4a5828f9808a3199db47fc3a10a163d4",
    "guide-81.mp4": "470a548af10dc9d9d19c3270726972df5745f501dca9798d998b0c73d9a73009",
    "guide-82.mp4": "cdc1c6fb6ab066ca95a7aad4499521bd34e7992a111ae681498551913442a2c7",
    "guide-83.mp4": "0381e0ba7cd4b2dbc06134dc67c3daee8c932ffc618d73c4a4d2ad75da8c6b14",
    "guide-84.mp4": "0cdc98ccb59ecbd481671f845da9b4b114c6e72968e1b0a6bbccf1a1049798a0",
    "guide-85.mp4": "6a4b901485c7347fd3cbb88087f3d29624d6ec4bb494c4ff8e73ee25042a9d7a",
    "guide-86.mp4": "d9fb6a5637a61631d4518282b9656bfe34e23f5e2dd9cb01ff99fa82f0c42bfb",
    "guide-50.mp4": "bf50000b2363141ebe5f8b2c48a1bd9c0f41637cc1ca032978093031b038c35c",
    "guide-51.mp4": "39e3ac9c386e9464522f5c5910de94be029a4c2f0e0475f22819e7984fd0a1b3",
    "guide-52.mp4": "69bb775ce0aa7234fce2c30f2abbedd43ff3550a154d2841c6d2a53515b86a14",
    "guide-62.mp4": "7bbd4fe81e837c39f5aef5d41358d914f77422f16caf94ba01a986d85f98ede5",
    "guide-65.mp4": "1cedd25eed36181b461321c7d012f133ae9af5cd6bc0b4f15225686dbbb2209b",
    "guide-25.mp4": "8bcefbb167056b7066dc66ffbcd0cbe7cc014013f27baaf0bac45b3ee2bbb915",
    "guide-26.mp4": "acb8743135b1b204bd904ab4311ee37ce29271472cc42d53f0e408767cb12be7",
    "guide-18.mp4": "165f6ea74b5fd1c80dcd08776c61fa3c8bddc08ae114a8f86bea9984d73b5285",
    "guide-19.mp4": "913127a8a9a6e4ed6e61eb4af76a2f6fab048fab9f9d54846777d38c9fc10f09",
    "guide-20.mp4": "73d0fc003be2dd3e9d3b783c6e67bb4e484a6d56ca465e358166fd05ddcc6a2c",
    "guide-22.mp4": "076616090d2ff7fbe9d18075d688cd16ccbbb1b9c75867f6d7164c5b42aca64c",
    "guide-23.mp4": "d5132fdce27545c4d92410f940bde701cf26e09081ec8a77b2b041b7c1d4827c",
    "guide-24.mp4": "d75b233e79820634ba5f894b5186d61ec5194790e44f778e362acb98dd79f0ed",
    "guide-64.mp4": "d2bd7667d0a6c1184e49068ba93150ef9cf6ebe5fe8c5ad292acc249ea33752f",
    "guide-waiting.mp4": "975c05f30e47e91c6c2e81435e6565e0fa113c4b52e3404ede4c205aa31c44cf",
    "guide-bookmark.mp4": "ac311f2cef1806cf9a62394bc917eed065dd7c344b2b83353c3170c7ae7ca105",
    "guide-rename.mp4": "416d8ebe0ab100a82169d0c6e86a53a23cf92e27e813ec48952dcf7c6d0a4a54",
    "guide-actor-gaps.mp4": "f11d9a4425436e1a2d1689e8c9b56f20dfe735c14ccbf9e98dfc93890ee1162b",
    "guide-series.mp4": "b6a2adfa75f7b808d725ed1f766776968ede873c505d4da656655e43b2043739",
    "guide-paste.mp4": "1dd2746cb53ddc8f5360695f8659738b3c2350996a663192e2bdfcd25b06ee5e",
    "guide-folder.mp4": "9d232b6f1e1bbef888b9cc0db4524d54c8ca1c29ce4405688d11256188894858",
    "guide-number.mp4": "eb4d7d251f486136248e4e001cf799fbba8088c5764d8ad8ef8a38a7afdf37ef",
    "guide-fields.mp4": "605c8ac97d2b5a5d0297c20c6c4cfe3f1b179af617994d0f6d1ac55bf1a78229",
    "guide-versions.mp4": "b3dae2f0fe552bb920616d7db76483c863df68e0d7a76b10ffe650291331d10b",
    "guide-filters.mp4": "5f710fda56ce32b5af0b1bfbcf46b0abd1ec015b295f211a9ae0f4d7b4f11c02",
    "guide-dialogue.mp4": "10007ad7af591498da7a7c583a2a3c9aa4832b037b1d71ae98f6bc93c6774f0f",
    "avera-full.mp4": "99ee5f6c613bc58039e67f4a4655ed5163b2181333778c59e2378f520e88ef09",
    "avera-30s.mp4": "505ce57de4cc4a5df1d6e4960efac84303c8caf072c4ec641cd1a341b3d8871f",
    "home.mp4": "a38ad50cc01eb73cddfca7b6f2ab01fe52efaf9506c7d51c90138a7decedc2cb",
    "call.mp4": "156cb29c0fcdabcdf80e961e173daece183ffd8ef69df87ba7f75e14f474fc4e",
    "promise.mp4": "80bb983dc06915deb8061799074a6720eb1a490d8cec399137c2a109f1626bbc",
}
INSTALL_NOTE = "assets/AVera-install.txt"
PLUGIN_SKILL = "assets/avera-plugin-builder.zip"
FILES = {INSTALL_NOTE} | {f"{name}.html" for name in PAGES} | {
    f"assets/{name}" for name in (*ART, *CLIPS, "site.js", "site.css", "chapters.css",
                                  "folio.js", "folio.css", "shelf.css", "tokens.css",
                                  "premiere.js", "premiere.css", "guide-demos.js", "guide-demos.css")
}
FILES.add(PLUGIN_SKILL)
MARKDOWN = ("README.md", "publishing/START.md", "publishing/RELEASE.md",
            "publishing/COMMUNITY.md", "publishing/NOTICES.md", "publishing/LAUNCH.md",
            "publishing/ART.md", "publishing/SHOWCASE_REVIEW.md")
PRIVATE = re.compile(
    r"(?i)(?:\.avera-local|\.avera-sandbox|file:///|[a-z]:[\\/]+users[\\/]+|"
    r"\b(?:localhost|127\.0\.0\.1|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+)\b|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:authorization|cookie)\s*:\s*\S+)"
)


def require(ok: bool, reason: str) -> None:
    if not ok:
        raise ValueError(reason)


class Page(HTMLParser):
    def __init__(self, name: str):
        super().__init__()
        self.name = name
        self.ids: set[str] = set()
        self.refs: list[str] = []
        self.tags: list[str] = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        self.tags.append(tag)
        if "id" in values:
            ident = values["id"]
            require(bool(ident) and ident not in self.ids, f"{self.name}: duplicate/empty id")
            self.ids.add(ident)
        if tag == "img":
            require("alt" in values and bool(values.get("src")), f"{self.name}: image description missing")
        if tag == "base":
            require(self.name == "404.html" and values.get("href") == "/AVera/", "unexpected base")
            return
        if "srcset" in values:
            require(tag == "source" and re.fullmatch(r"assets/[a-z-]+[.]png", values["srcset"]),
                    f"{self.name}: expected one local responsive image")
        for key in ("src", "href", "poster", "srcset", "data-cover"):
            if key not in values:
                continue
            ref = values[key]
            require(bool(ref), f"{self.name}: empty reference")
            if tag != "a" or key == "data-cover":
                require(not urlsplit(ref).scheme and not ref.startswith("/"),
                        f"{self.name}: expected a local asset")
            self.refs.append(ref)
        if "aria-controls" in values:
            self.refs.extend("#" + item for item in values["aria-controls"].split())


def check_site() -> None:
    disk = set()
    require(SITE.is_dir() and not SITE.is_symlink(), "invalid site directory")
    for item in SITE.rglob("*"):
        require(not item.is_symlink() and not getattr(item, "is_junction", lambda: False)(),
                "links not allowed in site")
        if item.is_dir():
            require(item == SITE / "assets", "unreviewed directory in site")
            continue
        require(item.is_file() and item.stat().st_nlink == 1, "expected an ordinary file")
        disk.add(item.relative_to(SITE).as_posix())
    require(disk == FILES, f"site inventory differs ({len(FILES-disk)} missing, {len(disk-FILES)} extra)")
    # Pin the reviewed download and fail if its instructions or examples drift from source.
    skill = SITE / PLUGIN_SKILL
    require(hashlib.sha256(skill.read_bytes()).hexdigest() ==
            "0f40e31b4b4e463e51f22ba33c2dc0d9cc2bdbe9e5b6d01d0c027012c7eda26c",
            "review the plugin skill archive before publishing")
    sources = {name: ROOT / "skills/avera-plugin-builder" / name for name in
               ("SKILL.md", "references/templates.md", "references/host_api.md", "scripts/validate_plugin.py")}
    for name in ("manifest.json", "plugin.py"):
        sources[f"assets/custom_category_asmr/{name}"] = ROOT / "plugins-examples/custom_category_asmr" / name
    with zipfile.ZipFile(skill) as archive:
        require(sorted(archive.namelist()) == sorted(f"avera-plugin-builder/{p}" for p in sources),
                "unexpected plugin skill contents")
        for name, path in sources.items():
            data = archive.read(f"avera-plugin-builder/{name}").decode("utf-8").replace("\r\n", "\n")
            require(data == path.read_text(encoding="utf-8"), f"update plugin skill archive: {name}")
    for name, expected in ART.items():
        raw = (SITE / "assets" / name).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == expected, f"review new asset first: {name}")
        require(not any(x in raw for x in (b"Exif\x00\x00", b"eXIf", b"iTXt", b"zTXt", b"tEXt",
                                          b"http://ns.adobe.com/xap/")), f"check metadata: {name}")
        if name == "avera-preview.webp":
            require(raw.startswith(b"RIFF") and raw[8:12] == b"WEBP" and b"ANIM" in raw[:64]
                    and len(raw) < 8_000_000, "review the inline trailer")
        if name == "social.jpg":
            require(len(raw) < 1_000_000, "GitHub preview exceeds the size limit")
    for name, expected in CLIPS.items():
        raw = (SITE / "assets" / name).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == expected, f"review new film first: {name}")
        require(raw[4:8] == b"ftyp" and 0 < raw.find(b"moov") < raw.find(b"mdat"),
                f"invalid or non-streamable clip: {name}")
        limit = {"avera-full.mp4": 50_000_000, "avera-30s.mp4": 10_000_000}.get(name, 4_000_000)
        require(len(raw) < limit, f"review clip size: {name}")
    text = {file: (SITE / file).read_text(encoding="utf-8")
            for file in FILES if file.endswith((".html", ".js", ".css", ".txt"))}
    for name, content in text.items():
        # This one non-clickable address was supplied for the installation tutorial.
        # Other locations, links, ports and repeated occurrences remain subject to review.
        if name == "guide.html":
            example = "例如 <code>http://192.168.1.10:8780</code>。"
            content = content.replace(example, "", 1)
        require(not PRIVATE.search(content), f"{name}: review local data before publication")
    require(text["assets/tokens.css"] == (ROOT / "packages/design-tokens/generated/tokens.css").read_text(
        encoding="utf-8"), "copy the current token export, do not edit it")
    # "Copy for AI" also works when the site is opened as a local file.
    handouts = re.findall(r'<pre><code id="install-note">(.*?)</code></pre>', text["guide.html"], re.S)
    require(len(handouts) == 1 and unescape(handouts[0]) + "\n" == text[INSTALL_NOTE],
            "guide.html: keep the copied and downloadable installation instructions identical")
    license_text = (ROOT / "LICENSE").read_text(encoding="utf-8").strip()
    # The URL inside the license is necessarily escaped in the HTML source.
    blocks = re.findall(r'<pre class="license"[^>]*>(.*?)</pre>', text["release.html"], re.DOTALL)
    require(bool(license_text) and len(blocks) == 1 and unescape(blocks[0]).strip() == license_text,
            "review the project license in the website")
    docs = {}
    for name in PAGES:
        file = name + ".html"
        page = docs[file] = Page(file)
        page.feed(text[file])
        page.close()
        require(all(page.tags.count(tag) == 1 for tag in ("main", "title", "h1")),
                f"{file}: main/title/heading")
    for name, page in docs.items():
        for ref in page.refs:
            u = urlsplit(ref)
            if u.scheme or u.netloc:
                require(u.scheme == "https" and u.netloc in {
                    "github.com", "dogmicats.github.io", "docs.github.com"
                }, f"{name}: review external destination")
                continue
            target = unquote(u.path) or name
            require(target in FILES, f"{name}: unresolved site path {target}")
            if u.fragment:
                require(target in docs and unquote(u.fragment) in docs[target].ids,
                        f"{name}: unresolved fragment in {target}")
    print(f"Site: {len(PAGES)} pages, {len(ART)} reviewed images, {len(CLIPS)} reviewed videos, "
          f"{sum(len(p.refs) for p in docs.values())} references, "
          f"{sum((SITE / n).stat().st_size for n in FILES):,} bytes")


def check_markdown() -> None:
    # Both publishing surfaces use the same reviewed files, including README images.
    referenced_art = set()
    count = 0
    for doc in MARKDOWN:
        src = ROOT / doc
        body = src.read_text(encoding="utf-8")
        refs = re.findall(r'\]\(([^)\s]+)\)|(?:src|srcset|href)="([^"]+)"', body)
        for md, html in refs:
            u = urlsplit(md or html)
            if u.scheme or u.netloc:
                require(u.scheme == "https", f"{doc}: unexpected link type")
                continue
            file = (src.parent / unquote(u.path)).resolve() if u.path else src
            require(file.is_relative_to(ROOT) and file.is_file(), f"{doc}: missing file {u.path}")
            if file.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".mp4"}:
                require(file.parent == (SITE / "assets").resolve() and (file.name in ART or file.name in CLIPS),
                        f"{doc}: unreviewed media {u.path}")
                referenced_art.add(file.name)
            if u.fragment:
                target = file.read_text(encoding="utf-8")
                anchor = unquote(u.fragment)
                require(f'id="{anchor}"' in target or f'<a name="{anchor}"></a>' in target,
                        f"{doc}: missing explicit anchor #{u.fragment}")
            count += 1
    print(f"Markdown: {len(MARKDOWN)} documents, {len(referenced_art)} shared media, {count} local references")


def release_versions() -> None:
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    base = version.split("-", 1)[0]
    keys = {
        "pyproject.toml": r'^version\s*=\s*"([^"]+)"',
        "apps/web/package.json": r'"version":\s*"([^"]+)"',
        "apps/desktop/package.json": r'"version":\s*"([^"]+)"',
        "apps/desktop/src-tauri/Cargo.toml": r'^version\s*=\s*"([^"]+)"',
        "apps/desktop/src-tauri/tauri.conf.json": r'"version":\s*"([^"]+)"',
        "apps/harmony/AppScope/app.json5": r'"versionName":\s*"([^"]+)"',
        "apps/mobile/pubspec.yaml": r'^version:\s*([^\s+]+)',
        "apps/userscript/avera-companion.user.js": r'@version\s+(\S+)',
    }
    problems = []
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        problems.append("VERSION: stable release version not set")
    for file, pattern in keys.items():
        content = (ROOT / file).read_text(encoding="utf-8")
        match = re.search(pattern, content, re.M)
        if not match or match.group(1) != base:
            line = content.count("\n", 0, match.start()) + 1 if match else "?"
            problems.append(f"{file}:{line} does not match the stable release version")
    require(not problems, "\n".join(problems))
    print("Stable version fields agree. Still verify tags, built artifacts, signatures and build numbers.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", action="store_true", help="also require stable version alignment")
    parser.add_argument("--export", type=Path, help="copy only the reviewed website into a new directory")
    args = parser.parse_args()
    check_site()
    check_markdown()
    if args.release:
        release_versions()
    if args.export:
        target = args.export.resolve()
        require(not target.is_relative_to(SITE), "export outside showcase")
        target.mkdir(parents=True, exist_ok=False)
        (target / "assets").mkdir()
        for file in sorted(FILES):
            shutil.copyfile(SITE / file, target / file)
        print(f"Exported {len(FILES)} reviewed files")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        sys.exit(f"Publication check stopped: {exc}")
