# wallet-helper

[🇫🇷](https://github.com/warith-harchaoui/wallet-helper/blob/main/LISEZMOI.md) · [🇬🇧](https://github.com/warith-harchaoui/wallet-helper/blob/main/README.md)

[![CI](https://github.com/warith-harchaoui/wallet-helper/actions/workflows/ci.yml/badge.svg)](https://github.com/warith-harchaoui/wallet-helper/actions/workflows/ci.yml) [![Licence : BSD-3-Clause](https://img.shields.io/badge/License-BSD%203--Clause-blue.svg)](https://github.com/warith-harchaoui/wallet-helper/blob/main/LICENSE) [![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](#) [![Local-first](https://img.shields.io/badge/privacy-local--first-2f6f5e.svg)](#la-promesse)

![wallet-helper Logo](https://raw.githubusercontent.com/warith-harchaoui/wallet-helper/main/assets/logo.png)

`wallet-helper` fait partie d'une collection de bibliothèques nommée **AI Helpers**, développée pour construire de l'intelligence artificielle.

Ne jamais relancer deux fois le même appel coûteux. wallet-helper est une mémoïsation persistante pour les appels coûteux (une requête d'API payante, un modèle lent, n'importe quelle fonction lourde) : un appel identique est servi depuis un stockage local au lieu d'être relancé, y compris après un redémarrage. Quand deux appels identiques démarrent en même temps, ils fusionnent : le second attend le résultat du premier et le réutilise au lieu de tourner en parallèle (single-flight).

Laissez une [⭐️](https://github.com/warith-harchaoui/wallet-helper) sur GitHub si mon aide le mérite.

Par [Warith HARCHAOUI](https://linkedin.com/in/warith-harchaoui)

## Documentation

[💻 Documentation](https://deraison.ai/ai-helpers/docs/wallet-helper-doc/)

[🗺️ Paysage](https://github.com/warith-harchaoui/wallet-helper/blob/main/PAYSAGE.md)

[📋 Exemples](https://github.com/warith-harchaoui/wallet-helper/blob/main/EXEMPLES.md)

## Ce que ça fait

Un appel lourd, on ne veut pas le payer deux fois. Deux causes de double exécution :

1. Vous le rappelez la semaine suivante. wallet-helper stocke chaque résultat sur disque, adressé par contenu à partir d'un namespace et des entrées (arguments, contenu d'un fichier ou octets), donc la répétition est servie depuis le stockage plutôt que recalculée.
2. Vous le lancez deux fois en même temps. Deux threads ou deux processus démarrent le même appel lent avant que l'un ne finisse. wallet-helper laisse l'un l'exécuter et fait attendre les autres pour ce résultat, donc le travail n'a lieu qu'une fois.

C'est adressé par contenu : un fichier d'entrée renommé fait quand même mouche et deux entrées différentes n'entrent jamais en collision. Le stockage par défaut est un dossier de fichiers JSON, simple à lire et à supprimer. Un backend SQLite ajoute un stockage partagé et sûr en concurrence, plus le single-flight entre processus. Un petit serveur HTTP centralise cette déduplication pour plusieurs clients.

## Comment ça marche

![Comment wallet-helper fonctionne : le même appel coûteux, facturé une seule fois](https://raw.githubusercontent.com/warith-harchaoui/wallet-helper/main/assets/diagrams/comment-ca-marche.png)

## Installation

Le seul prérequis est **Python 3.10 ou plus récent**. Pour installer Python :

- 🍎 **macOS** ([Homebrew](https://brew.sh)) : `brew install python`
- 🐧 **Ubuntu/Debian** : `sudo apt update && sudo apt install -y python3 python3-pip`
- 🪟 **Windows** (PowerShell) : `winget install Python.Python.3.12`

Installez depuis PyPI :

```bash
pip install wallet-helper
```

Ou depuis les sources :

```bash
git clone https://github.com/warith-harchaoui/wallet-helper.git
cd wallet-helper
pip install -e .
```

La commande `wallet-helper` arrive avec l'installation de base. Les surfaces HTTP sont des extras optionnels :

```bash
pip install "wallet-helper[api]"   # serveur HTTP de dédup -> fastapi, uvicorn
pip install "wallet-helper[mcp]"   # outils MCP + ce qui précède -> fastapi-mcp
```

L'extra `[mcp]` ajoute une seconde commande, `wallet-helper-mcp`, qui sert l'API HTTP et un endpoint `/mcp` depuis la même app, sur `127.0.0.1:8012` sauf si `WALLET_HELPER_HOST` / `WALLET_HELPER_PORT` disent autre chose.

## Prise en main rapide

Mémoïsez n'importe quelle fonction en une ligne. Le résultat est stocké sur disque et réutilisé au prochain appel identique, cette exécution ou la semaine prochaine. Ce bloc tourne tel quel : trois appels, deux secondes dépensées une seule fois.

```python
import time

from wallet_helper import memoize

calls = 0


@memoize
def slow_square(n):
    global calls
    calls += 1
    time.sleep(2)  # tient lieu d'un appel d'API lent et facturé
    return n * n


for _ in range(3):
    slow_square(12)
print(f"{calls} real call(s) for 3 calls")
# 1 real call(s) for 3 calls
```

Lancé une seconde fois, il affiche `0 real call(s)` : le magasin survit au processus. En usage réel, la fonction lente est un appel payant :

```python
from wallet_helper import memoize


@memoize
def transcribe(path):
    return call_some_paid_api(path)  # lent et facturé ; s'exécute au plus une fois par fichier


transcribe("reunion.wav")  # s'exécute, stocke le résultat
transcribe("reunion.wav")  # servi depuis le stockage, pas de second appel
```

Un argument fichier est identifié par son contenu, pas par son chemin. Le même fichier atteint sous un autre nom ou une copie octet pour octet dans un autre dossier, fait donc mouche et deux fichiers différents ne se télescopent jamais même si leurs noms se ressemblent :

```python
transcribe("reunion.wav")  # s'exécute
transcribe("archive/reunion.wav")  # une copie de mêmes octets, servie depuis le stockage
```

Ignorez un argument qui ne devrait pas changer le résultat, par exemple un handle client :

```python
@memoize(ignore=("client",))
def fetch(doc_id, client):
    return client.get(doc_id)
```

Inspectez ou videz le cache d'une fonction, comme `functools.lru_cache` :

```python
transcribe.cache_info()
# {'entries': 1, 'hits': 1, 'lifetime_hits': 1, 'lifetime_misses': 1}
transcribe.cache_clear()  # oublier les résultats stockés de cette fonction
```

Deux appels dont un servi depuis le stockage : une entrée, une touche puis un raté — le premier appel, qui a bien dû s'exécuter.

Fixez une fenêtre de fraîcheur avec `ttl` (secondes) et partagez un stockage sur tout un parc en pointant vers un serveur :

```python
from wallet_helper import Wallet, RemoteLedger, memoize


@memoize(ttl=3600)  # les résultats expirent après une heure
def price(symbol):
    return call_pricing_api(symbol)


wallet = Wallet(RemoteLedger("http://cache.internal:8000"))


@memoize(wallet=wallet)  # chaque machine déduplique via un serveur
def transcribe(path):
    return call_some_paid_api(path)
```

Bloquer une répétition au lieu de la servir. Un appel payant qui ne doit pas être payé deux fois dans une fenêtre, mais qui redevient un appel nouveau et légitime une fois la fenêtre passée (le même prompt au même modèle, remesuré un mois plus tard), prend `on_repeat="refuse"` : pendant `ttl`, la répétition lève `AlreadyPaid` et rien ne s'exécute ; après `ttl`, elle s'exécute de nouveau.

```python
from wallet_helper import AlreadyPaid, memoize


@memoize(ttl=15 * 86400, on_repeat="refuse")  # bloqué 15 jours, puis autorisé
def ask(model, prompt, replicate):
    return call_paid_llm(model, prompt)


try:
    ask("some/model", "Le ciel est-il bleu ?", replicate=1)
except AlreadyPaid as e:
    print(e)  # appel identique déjà payé (date) ; de nouveau autorisé après (date)
```

Les fonctions asynchrones marchent pareil. C'est le résultat qui est mis en cache, jamais la coroutine et les `await` concurrents fusionnent :

```python
@memoize
async def fetch(url):
    return await http_get(url)
```

La commande `wallet-helper` inspecte et gère le stockage (par défaut `$WALLET_HELPER_DIR`, puis `~/.cache/wallet-helper`) :

```bash
wallet-helper stats   # combien de résultats en cache et combien d'appels évités
wallet-helper path    # où vit le stockage
wallet-helper evict --older-than 86400 --max-entries 1000   # élaguer les entrées expirées, anciennes ou en surnombre
wallet-helper clear   # vider le stockage
```

Pour un stockage partagé et le single-flight entre processus, utilisez le backend SQLite ou le serveur HTTP. Voir [EXEMPLES.md](https://github.com/warith-harchaoui/wallet-helper/blob/main/EXEMPLES.md).

## Compteurs

`cache_info()`, vu dans la prise en main, renvoie quatre compteurs. `entries` puis `hits` décrivent ce qui existe **maintenant**. Les compteurs à vie décrivent tout ce que le magasin a **jamais** fait.

La distinction n'est pas de la pédanterie. `hits` est stocké *dans* chaque enregistrement, donc évincer ou expirer une entrée détruit la trace de chaque appel qu'elle a économisé. Sur un magasin de cinq entrées réutilisées cent fois chacune, `evict(max_entries=2)` a fait passer le total rapporté de 500 à 200 — soixante pour cent des appels économisés, disparus, sans que rien ne lève.

L'éviction puis le TTL étant des fonctionnalités de ce paquet, un cache de longue durée sous-estimait sa propre valeur — d'autant plus qu'il faisait bien son ménage. `lifetime_hits` survit aux deux.

`lifetime_misses` est ce qui donne un sens au nombre. Un compte de touches seul
ne dit pas si un cache est rentable — 500 touches, c'est excellent sur 520
appels puis médiocre sur 50 000 :

```python
info = transcribe.cache_info()
taux = info["lifetime_hits"] / (info["lifetime_hits"] + info["lifetime_misses"])
```

## État

Éprouvé en production : 142 tests (doctests compris), une barrière de CI (intégration continue) au vert à chaque push puis des versions publiées sur PyPI selon le versionnage sémantique (voir les badges ci-dessus). Ce qui est livré aujourd'hui :

- **bibliothèque** avec `Wallet` et le décorateur `@memoize` (synchrone et `async def`), sur un `Ledger` (fichiers JSON), un `SqliteLedger` (un fichier partagé) ou un `RemoteLedger` (un serveur HTTP). Le single-flight en processus est intégré.
- **single-flight entre processus** via le backend SQLite ou le serveur. Trois mécanismes garantissent une seule exécution entre machines :
  - un **jeton de fencing** — une valeur aléatoire puis unique attribuée à chaque bail. Un nouveau leader qui reprend un bail périmé en reçoit une nouvelle, si bien qu'une écriture tardive portant l'ancienne ne correspond plus puis se voit rejetée ;
  - un **délai de bail**, pour qu'un leader mort ne bloque jamais les attendants ;
  - un **heartbeat**, pour qu'un travail long garde son bail.

  Les doublons se fondent tant que le leader finit dans son bail ou maintient son heartbeat.
- **durée de vie et éviction** : `ttl` par entrée, stale-while-revalidate optionnel, une politique `evict` par âge ou nombre d'entrées et un plafond automatique (`max_entries`).
- **`wallet-helper`** : une seule commande, avec `stats`, `path`, `clear` et `evict`, pour inspecter et purger le stockage.
- **serveur HTTP de déduplication** (l'extra `[api]`) plus `RemoteLedger`, pour que plusieurs clients sur n'importe quelle machine partagent un point de déduplication.
- **outils MCP** (l'extra `[mcp]`) : le même serveur HTTP de déduplication exposé comme outils MCP pour tout hôte agentique compatible, servi par une seconde commande, `wallet-helper-mcp`.

## Construit sur os-helper

wallet-helper fait partie de la suite AI Helpers et s'appuie sur [os-helper](https://github.com/warith-harchaoui/os-helper) pour le hachage adressé par contenu, les utilitaires de chemins, les dossiers temporaires et la journalisation. C'est une seule dépendance directe, qui entraîne quelques bibliothèques transitives courantes (requests, pyyaml, tqdm, etc.). wallet-helper est local-first et ne nécessite aucun service séparé, mais n'est pas sans dépendance.

## Architecture

| Pièce | Rôle |
|---|---|
| `make_key` | Hachage de contenu d'un namespace et d'un payload (arguments, contenu de fichier ou octets). |
| `Ledger` | Stockage par défaut : un fichier JSON par entrée. |
| `SqliteLedger` | Un fichier SQLite partagé, compteurs atomiques, TTL et le bail claim/submit/release/extend. |
| `RemoteLedger` | Un `LedgerLike` qui parle au serveur, donc `Wallet(RemoteLedger(url))` déduplique sur tout un parc. |
| `Wallet` / `memoize` | Porte d'entrée : recherche, single-flight (en processus ou via le bail), puis stockage. |
| `wallet_helper.api` | Serveur HTTP qui centralise la déduplication pour plusieurs clients. |

## Tests

```bash
make install   # installation éditable avec les extras dev et api
make lint      # ruff (PEP 8 et ordre des imports)
make test      # pytest et doctests
make           # lint puis test
```

La CI est volontairement une barrière légère : le balayage exhaustif de toutes
les versions de Python a sa place sur la machine d'un contributeur, avant le
push, où `.githooks/pre-push` (activé une fois par clone avec
`git config core.hooksPath .githooks`) bloque le push si `ruff check`,
`ruff format --check` ou `pytest` échoue. Deux jobs tournent à chaque push et
à chaque pull request, un troisième une fois par semaine.

- **gate** — sur un seul Python (3.12) sous Linux, avec les extras `[dev,api]` :
  `ruff check .` puis `ruff format --check .` (un ruff épinglé à une version
  connue, pour qu'une nouvelle règle par défaut ne fasse pas passer la barrière
  au rouge par surprise), toute la suite, puis la fumée d'installation :
  `wallet-helper` répond à `--version` et `--help` et
  `scripts/smoke_install.py` prouve qu'un aller-retour de mémoïsation n'exécute
  le travail qu'une seule fois.
- **smoke-os** — la même fumée d'installation sous 🍎 macOS et 🪟 Windows
  (Python 3.13, extra `[api]`, plus l'import et sa version), chaque lundi et sur
  déclenchement manuel plutôt qu'à chaque push : le test entre processus
  s'appuie sur le multiprocessing par `spawn`, très lent sur un runner Windows,
  et la fumée seule suffit à dire ce que « vérifié sous Windows aussi » veut
  dire ici.
- **floor** — `pip install .` puis `import wallet_helper` sous Python 3.10, pour
  que la promesse `requires-python = ">=3.10"` repose sur une preuve au lieu
  d'être une affirmation que personne n'a jamais exécutée.

## La promesse

wallet-helper fait partie d'une suite « local-first », soucieuse de
souveraineté et comme os-helper c'est une petite boîte à outils, pas un
service. Plutôt que d'en faire un argument marketing, voici la réalité honnête,
cas par cas :

1. **Garanti local.** Le `Ledger` par défaut (un dossier de fichiers JSON) et le
   `SqliteLedger` (un seul fichier) vivent sous `$WALLET_HELPER_DIR`, ou
   `~/.cache/wallet-helper`, sur votre machine. Rien n'est envoyé, aucune
   télémétrie, aucun compte. Vos résultats mis en cache — comme les entrées qui
   les indexent — ne quittent jamais le disque.

2. **Là où le local n'est pas possible : la réserve.** wallet-helper existe pour
   *éviter* de relancer votre appel coûteux ; il ne fait aucune requête réseau
   de lui-même. La seule exception est voulue : le serveur de dédup optionnel
   (`[api]`) et `RemoteLedger` parlent HTTP pour qu'une flotte partage un même
   point de dédup ; ils ne s'adressent qu'à l'endpoint que vous leur
   indiquez.

3. **Votre décision.** wallet-helper stocke ce que votre fonction renvoie ; si
   cette fonction appelle une API cloud payante, c'est le choix de votre code,
   jamais celui de wallet-helper. Pointez `RemoteLedger` vers votre propre hôte
   et le stockage partagé reste souverain ; pointez-le vers un tiers, c'est
   aussi votre choix, jamais un défaut.

## En tant que skill d'agent

`skills/wallet-helper/` empaquette wallet-helper comme **skill Claude** *et* skill
**OpenCode**, pour qu'un agent puisse s'en saisir à votre place. Voir
[`skills/README.md`](https://github.com/warith-harchaoui/wallet-helper/blob/main/skills/README.md) pour l'installer (liens
symboliques vers `~/.claude/skills/` et `~/.opencode/skills/`) et
[`TRIGGERS.md`](https://github.com/warith-harchaoui/wallet-helper/blob/main/TRIGGERS.md) pour le catalogue exhaustif des
déclencheurs — `scripts/check_triggers.py` maintient la description du skill
alignée dessus ; la suite de tests échoue si une capacité cesse d'être
nommée.

## Auteur

- [Warith HARCHAOUI](https://linkedin.com/in/warith-harchaoui).

## Licence

`wallet-helper` est distribué sous licence **BSD-3-Clause**. Voir [LICENSE](https://github.com/warith-harchaoui/wallet-helper/blob/main/LICENSE).
