# Spécification MQTT

Sujet 1, bâtiment intelligent. Broker : Mosquitto 2.0.18. Client : paho-mqtt 2.2.

Chaque choix de cette spécification est vérifié par un test exécutable, `validate_design.py`, sur un broker réel (section 9).

## 1. Principes

1. **Deux espaces de noms.**
   - `campus/…` est le **plan physique** : capteurs, actionneurs et énergie. La hiérarchie suit le bâtiment, ce qui permet les abonnements par bloc ou par salle avec `+` et `#`.
   - `sma/…` est le **plan agents** : statut, négociation, connaissances, contrôle des runs. La hiérarchie suit le protocole.
2. **Le topic dit qui parle et de quoi ; la charge utile dit quand, dans quel run et à quelle itération.** Le `run_id` n'est pas dans le topic, sinon l'arborescence grossirait à chaque exécution. Il sert de filtre dans la charge utile.
3. **Un écrivain par topic feuille.** L'identifiant de l'émetteur est le dernier niveau des topics `sma/…`. L'ACL l'impose : un agent ne peut écrire que sous son propre identifiant (section 8).
4. **Les messages retenus sont un état durable, avec un cycle de vie prévu** (guide, §14). Aucune commande n'est retenue, ni aucune itération de négociation.

## 2. Grammaire des topics (EBNF)

```ebnf
topic        = physique | agents ;
physique     = "campus/", bloc, "/", salle, "/", ( capteur | actionneur )
             | "campus/energie/", source, "/mesure/", grandeur_e ;
capteur      = "capteur/", grandeur ;
actionneur   = "actionneur/", equipement, "/", ( "cmd" | "etat" ) ;
agents       = "sma/agent/", id, "/statut"
             | "sma/consensus/", cycle, "/", ( "lambda/", id | "decision/", id | "restart" | "stop" )
             | "sma/nash/", cycle, "/", ( "tour/", id | "certificat" )
             | "sma/central/", cycle, "/", ( "demande/", id | "allocation" )
             | "sma/kb/", predicat
             | "sma/run/", id, "/controle"
             | "sma/metrics/", cycle ;
grandeur     = "temperature" | "luminosite" | "presence" | "puissance" ;
equipement   = "chauffage" | "eclairage" | "borne" ;
source       = "pv" | "batterie" | "reseau" ;
grandeur_e   = "puissance" | "soc" ;
predicat     = "tarif" | "occupation" | "contrat" ;
bloc | salle = alnum, { alnum } ;
id           = minalnum, { minalnum }, { "-", minalnum, { minalnum } } ;   (* ex. hvac-101 *)
cycle        = "0" | chiffre_nz, { chiffre } ;                              (* pas de zéro non significatif *)
```

Les identifiants des appareils et leur topic sont **dérivés de la base de connaissances** (propriété `mqttTopic` de l'ontologie). Ils ne sont pas codés en dur dans les agents. La grammaire est traduite en expression régulière dans `validate_design.py` : test T1, 9 topics valides acceptés et 5 invalides rejetés.

**Abonnements types :**

| Abonnement | Abonné | Ce qu'il reçoit |
|---|---|---|
| `campus/blocA/+/capteur/temperature` | supervision | toutes les températures du bloc A |
| `campus/blocA/salle101/#` | hvac-101 | tout ce qui concerne la salle 101 |
| `sma/agent/+/statut` | tous les agents | présence des agents (LWT) |
| `sma/consensus/+/lambda/hvac-102` | voisins de hvac-102 **uniquement** | prix de hvac-102 à chaque itération |
| `sma/consensus/{t}/lambda/+` | EnergyAgent | toutes les itérations (détection de panne, section 6) |

Un agent ne s'abonne **pas** à `sma/consensus/#` : le graphe de communication (anneau, maillage, complet) est réalisé par ses abonnements. C'est ce qui rend la topologie de Q2 réelle sur le broker, et pas seulement simulée.

## 3. Tableau des topics, QoS et messages retenus

La version complète, avec une justification par ligne, est dans `topics.csv`. Résumé :

| Topic | Publieur | QoS | Retenu | Pourquoi |
|---|---|---|---|---|
| `campus/{bloc}/{salle}/capteur/{grandeur}` | capteur | 0 | non | La mesure suivante corrige une perte. Une mesure retenue serait prise pour l'état courant. |
| `…/actionneur/{equipement}/cmd` | agent | 1 | **non** | Une commande perdue laisse la salle sans pilotage. Une commande retenue serait rejouée par un actionneur qui redémarre (test T7). |
| `…/actionneur/{equipement}/etat` | actionneur | 1 | oui | Dernier état réel, utile aux abonnés tardifs. |
| `campus/energie/{source}/mesure/{grandeur}` | EnergyAgent | 0 | non | Comme les capteurs. |
| `sma/agent/{id}/statut` | agent, et broker (LWT) | 1 | oui | Présence des agents, y compris pour un abonné tardif. Filtrée par `run_id` et par `ts` (T6). |
| `sma/consensus/{cycle}/lambda/{id}` | agent | 1 | **non** | Chaque itération compte pour l'invariant Σz = Σℓ. Retenue, une valeur d'un ancien cycle polluerait le suivant. |
| `sma/consensus/{cycle}/restart` | EnergyAgent | 1 | non | Tous les agents doivent redémarrer sur la même topologie. |
| `sma/consensus/{cycle}/stop` | EnergyAgent | 1 | non | Arrêt commun à l'itération `stop_at`. Ajouté à l'étape 5 : un agent ne peut pas décider seul de s'arrêter, sinon ses voisins l'attendent indéfiniment. L'EnergyAgent observe l'excès exact grâce à l'invariant Σz = Σℓ. |
| `sma/consensus/{cycle}/decision/{id}` | agent | 1 | oui | Résultat consultable, écrasé au cycle suivant. |
| `sma/nash/{cycle}/tour/{id}` | agent (S2) | 1 | non | La part de facture dépend de P : chaque coup doit être reçu. |
| `sma/central/{cycle}/…` | agents, coordinateur (S4) | 1 | allocation : oui | Référence centrale. |
| `sma/kb/{predicat}` | service de la base de connaissances | 1 | oui | Connaissance durable. La charge utile porte la version et le sha256 de l'ontologie. |
| `sma/run/{id}/controle` | simulateur | 1 | oui | Fixe le `run_id` courant. |
| `sma/metrics/{cycle}` | collecteur | 0 | non | Journalisation non critique. |

**Pourquoi pas de QoS 2.** QoS 2 garantit « exactement une fois » au prix de 4 paquets par message, au lieu de 2 en QoS 1. Pour une négociation de plusieurs centaines d'itérations par cycle, ce surcoût double le trafic. Une déduplication applicative obtient le même effet. Le test T4 publie 4 messages : 2 doublons et 1 message tardif d'un autre cycle sont ignorés.

## 4. Format des messages

### 4.1 Enveloppe commune (`message.schema.json`, JSON Schema 2020-12)

```json
{"@context": "context.jsonld",
 "msg_id": "6f1c…-uuid4", "ts": "2026-10-08T09:15:00.000Z",
 "source": "sensor-101-t", "run_id": "run-2026-11-13a",
 "type": "observation", "valeur": 27.4, "unite": "unit:DEG_C"}
```

- `ts`, `source`, `valeur` et `unite` reprennent l'exemple de l'énoncé.
- `msg_id` sert à la déduplication.
- `run_id` isole les exécutions entre elles.
- `cycle` et `iter` indexent la négociation.
- `valid_until` et `mode` assurent la sûreté des commandes.

Des contraintes conditionnelles (`if/then`) imposent les champs requis par type :

| Type | Champs requis en plus |
|---|---|
| `observation` | `unite` |
| `command` | `unite`, `cycle`, `valid_until`, et une puissance positive |
| `status` | `valeur.etat` dans {online, offline, degraded} |
| `consensus` | `cycle`, `iter`, `valeur.{pi, z, deg}` |

Le schéma refuse les clés inconnues (`additionalProperties: false`). Test T2 : 4 messages valides acceptés, 5 invalides rejetés.

### 4.2 Sémantique (`context.jsonld`)

Le même message est un JSON pour l'agent et un graphe RDF pour un outil sémantique (guide, §14) :

| Clé | IRI |
|---|---|
| `ts` | `sosa:resultTime` |
| `valeur` | `sosa:hasSimpleResult` |
| `unite` | `qudt:unit` (codes `unit:DEG_C`, `unit:KiloW`, `unit:LUX`) |
| `source` | `prov:wasAttributedTo` |
| `type` | `sosa:Observation`, `saref:Command` ou `saref:State` |

Les clés propres au protocole (`pi`, `z`, `cycle`, `iter`) sont dans l'espace de noms du projet `sb:`, le même que l'ontologie OWL.

C'est un **alignement léger** (*lightweight alignment*), et il faut l'écrire tel quel dans l'article. Les ontologies SOSA, SAREF et QUDT ne sont pas importées : on réutilise leurs IRI.

## 5. Détection des pannes : LWT et délai applicatif

**Last Will and Testament.** À la connexion, chaque agent dépose un testament :

- topic `sma/agent/{id}/statut` ;
- charge utile `{"etat": "offline", "run_id": …}` ;
- QoS 1, retenu.

Juste après, il publie `online`, retenu lui aussi.

**Mesure sur broker réel.**

| Panne | keep-alive | Délai de publication du LWT | Théorie (1,5 × keep-alive) |
|---|---|---|---|
| Socket fermé (crash du processus) | 2 s | **0,1 s** | sans objet (fermeture TCP) |
| Silencieuse (réseau coupé, processus figé) | 2 s | 2,1 à 7,9 s (sur 7 essais) | 3 s |
| Silencieuse | 4 s | 10,7 s | 6 s |
| Silencieuse | 6 s | 10,6 s | 9 s |
| Silencieuse | 10 s | 16,7 s | 15 s |

Mesures finales après correctif `TCP_NODELAY` (étape 7, `experiments/mqtt_measurements.py`, `results/mqtt_measurements.json`), silence mesuré depuis le dernier paquet : **3,5 à 3,7 s** pour un keep-alive de 2 s et **15,6 à 15,7 s** pour 10 s. Ce sont les valeurs citées dans l'article.

Le délai réel varie et dépasse le plus souvent la théorie, de 1,5 à 5 s. Deux raisons :

- le compte à rebours part du dernier paquet reçu, et non de l'instant de la panne ;
- le broker vérifie les keep-alive avec une certaine granularité.

**Conséquence de conception.** Un cycle de consensus dure de l'ordre de quelques secondes, alors que le LWT met jusqu'à 17 s avec un keep-alive de 10 s. La détection doit donc avoir **deux niveaux** (diagramme `sequence_panne`) :

1. **Délai applicatif par itération** (τ_iter = 500 ms).
   - Un voisin silencieux devient *suspect*.
   - L'itération attend : une valeur périmée n'est jamais réutilisée, car cela casserait l'invariant (guide, §11).
   - L'EnergyAgent lit toutes les itérations. Après 3 itérations manquées, il publie `restart` avec la liste des exclus. Les agents réinitialisent z_i := ℓ_i, ce qui rétablit Σz = Σℓ.
2. **LWT : confirmation.** Le suspect est déclaré mort pour les cycles suivants. Il est réintégré au cycle suivant sa reconnexion, jamais en cours de cycle.

**Limite assumée.** L'EnergyAgent est un point de défaillance unique pour la gestion des pannes. Il ne fixe pas les prix et ne calcule pas les allocations, mais il centralise la décision de redémarrer. À discuter dans l'article ; l'alternative est une élection de leader parmi les survivants.

## 6. Cycle de vie des messages retenus

Le piège est décrit dans le guide (§14) : un `offline` retenu d'une exécution précédente est relu au démarrage, et chaque agent croit ses voisins morts. Quatre parades :

1. **`persistence false`** dans `broker/mosquitto.conf` : un broker redémarré est vide.
2. **Filtre par `run_id`.** `NeighborTable` ignore tout statut d'un autre run, même si le broker n'a pas redémarré.
3. **Le plus récent l'emporte.** Au sein du run courant, seul le statut de `ts` le plus récent compte : un `online` récent annule un `offline` antérieur.
4. **Indexation par (cycle, itération).** Les messages de négociation sont indexés ainsi, et un message tardif d'un autre cycle est rejeté (T4).

Le test T6 dépose volontairement un `offline` retenu d'un ancien run et vérifie trois choses : il est ignoré ; la séquence online, offline, online donne bien « vivant » ; un abonné tardif ne reçoit que le dernier état.

## 7. Sûreté des commandes

- Chaque commande porte `valid_until = t + Δt`.
- Une fois ce délai passé sans nouvelle commande, l'actionneur applique `safe_default` (consigne hors-gel de 12 °C pour le chauffage) et le publie sur `…/etat`.
- Une commande n'est jamais retenue (T7).
- L'agent considère comme action effective **l'état réel renvoyé** par l'actionneur, et non la commande envoyée : A_t de S_t = Model(S_t-1, O_t, A_t-1).

## 8. Sécurité (bonus)

- **Authentification.** `allow_anonymous false` et un fichier de mots de passe. L'écouteur de développement 1883 n'écoute que sur localhost.
- **Contrôle d'accès** (fichier `broker/acl`). C'est le principe du moindre privilège. Les règles `pattern … %u` limitent chaque client à ses propres topics : un agent ne peut ni usurper le prix d'un voisin, ni publier son statut. Le test T3 tente une usurpation : `hvac-101` publie un faux prix de 999 sur `sma/consensus/5/lambda/hvac-102`. Le broker l'écarte, et la publication légitime passe.
- **TLS.** Un écouteur 8883 en TLS 1.2 est prévu dans `broker/mosquitto.conf`, commenté tant que les certificats ne sont pas générés.

**Ce que l'ACL ne protège pas.** Un agent authentifié peut publier sur **son propre** topic un prix faux ou une valeur de z falsifiée : c'est l'agent malveillant. Il faut le traiter dans la section Discussion, avec deux pistes : un consensus robuste de type W-MSR, ou une vérification de plausibilité à partir de la puissance mesurée.

## 9. Validation

```bash
cd design/mqtt && python validate_design.py
```

```
T1 grammaire       OK  (9 valides acceptes, 5 invalides rejetes)
T2 schema JSON     OK  (4 valides, 5 invalides rejetes)
T3 ACL             OK  (usurpation du prix de hvac-102 bloquee, publication propre relayee)
T4 QoS 1 / dedup   OK  (4 recus : 2 doublons et 1 message d'un autre cycle ignores)
T5a LWT (crash)    OK  (socket ferme : offline publie 0.1 s apres, sans attendre le keepalive)
T5b LWT (silence)  OK  (offline publie 7.5 s apres le dernier trafic ; theorie 1,5 x keepalive = 3 s)
T6 retained        OK  (offline d'un ancien run ignore ; online recent l'emporte ; retardataire = dernier etat)
T7 cmd non retenue OK  (un actionneur qui redemarre ne rejoue pas une commande perimee)
```

`Deduplicator` et `NeighborTable` sont définis dans ce script pour pouvoir être testés dès la conception. Ils seront déplacés dans le paquet `smas.comm` à l'étape 5, avec les mêmes tests.
