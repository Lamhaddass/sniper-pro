# Guide d’utilisation de SNIPER PRO

## 1. Lancer l’application sous Windows

1. Décompressez l’archive ZIP du code source. Installez Python 3.11 ou une version ultérieure et Node.js 22.12 ou une version ultérieure.
2. Exécutez `Setup-Desktop.cmd` pour la configuration initiale, puis lancez l’application avec `Launch-Desktop.cmd`.
3. Ouvrez **Chart Trade** et connectez-vous sur la page du courtier. Sélectionnez une paire de devises et vérifiez dans **Analyse du marché** que les cours sont à jour.

L’application utilise la connexion Internet de votre ordinateur. Laissez l’ordinateur et l’application allumés pour poursuivre la surveillance et l’envoi des signaux. Pour installer l’édition prête à l’emploi, téléchargez `SNIPER-PRO-Setup.exe` depuis les [versions GitHub](https://github.com/Lamhaddass/sniper-pro/releases/latest).

## 2. Connecter un bot Telegram

1. Ouvrez [BotFather](https://t.me/BotFather) dans Telegram. Envoyez `/newbot` et suivez les instructions pour créer votre bot.
2. Dans SNIPER PRO, ouvrez **Réglages des signaux → Connexion Telegram → Ajouter une clé**. Collez le jeton du bot dans le champ de la clé secrète, puis choisissez **Vérifier**.
3. Dans les cinq minutes, envoyez la commande `/start …` affichée par SNIPER PRO à votre bot dans une conversation privée. Revenez dans l’application et choisissez **Associer la conversation**.
4. Sélectionnez **Envoyer un exemple TEST** et vérifiez que vous le recevez dans votre conversation privée avec le bot.

Saisissez votre jeton uniquement dans l’application. En cas de divulgation, générez-en un nouveau avec BotFather et refaites l’association.

## 3. Connecter un canal Telegram (facultatif)

1. Ajoutez le même bot comme administrateur de votre canal Telegram et autorisez-le à **publier des messages**.
2. Ouvrez **Réglages des signaux → Canal Telegram**. Saisissez le nom public du canal, par exemple `@your_channel`, ou son lien public, par exemple `https://t.me/your_channel`. Sélectionnez **Vérifier**.
3. Activez **Envoyer les signaux au canal**. Sélectionnez ensuite **Envoyer un exemple TEST** dans la section du canal et vérifiez sa réception.

Une fois l’envoi activé, le même bot transmet les signaux admissibles à votre conversation privée et à votre canal. Le canal doit avoir un nom d’utilisateur public. Les liens d’invitation privés et les groupes ordinaires ne sont pas pris en charge.

## 4. Lancer les signaux et consulter les résultats

1. Dans **Réglages des signaux**, choisissez les paires et une durée de **1M** ou **5M**. Le mode de concordance des indicateurs de la stratégie manuelle propose EMA, RSI et MACD.
2. Dans les réglages du moteur d’analyse, sélectionnez le mode d’envoi Telegram qui correspond au compte ouvert dans le graphique. Le **mode fantôme (Shadow)** affiche l’analyse localement sans envoyer de message à Telegram.
3. Définissez le nombre maximal de signaux et la durée de la session, puis choisissez **ON · Démarrer**. Pour arrêter l’envoi de nouveaux signaux, choisissez **OFF · Arrêter l’envoi**.
4. Ouvrez **Automatisation et résultats**. **DIRECT** correspond au résultat de la première entrée. Après une perte directe, le résultat **GALE 1** s’affiche lorsque les données nécessaires sont disponibles. Les résultats des signaux reposent sur les cours observés dans le graphique. L’utilisateur passe lui-même ses ordres chez le courtier.

Les messages du bot et du canal suivent la langue sélectionnée dans SNIPER PRO. Après un changement de langue, les nouveaux signaux utilisent la nouvelle langue et les mises à jour conservent la langue du signal d’origine.

## 5. Résoudre les problèmes d’envoi

- **Le test du bot n’est pas arrivé.** Vérifiez que vous avez envoyé la commande d’association au bon bot dans une conversation privée, puis relancez la vérification.
- **Seul le bot a reçu le test.** Vérifiez le nom public du canal, l’autorisation de publication et l’option d’envoi au canal.
- **Le test est arrivé, mais les signaux en direct n’arrivent pas.** Vérifiez que la session est active, que le mode d’envoi correspond au compte et que les cours sont à jour. L’envoi exige une bougie clôturée admissible et un rendement observé récent pour l’actif et la durée concernés.

