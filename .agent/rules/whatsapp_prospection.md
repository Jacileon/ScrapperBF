# Règles de Prospection WhatsApp — Veille BF

Ces règles s'appliquent à tout agent chargé d'envoyer les messages de prospection WhatsApp depuis `messages_50_entreprises.md` ou `messages_100_entreprises_lot2.md`.

---

## 1. Anti-Bannissement & Rythme d'Envoi (Obligatoire)
- **Ne JAMAIS utiliser** `navigate_page("https://web.whatsapp.com/send?phone=...")` en boucle : cela déclenche la déconnexion QR et le blocage du compte.
- **Toujours utiliser la recherche interne de WhatsApp Web** ("Nouvelle discussion" / barre de recherche) pour ouvrir chaque contact.
- **Format de chaque envoi :** 3 messages espacés de quelques secondes (exactement tels que rédigés dans les fichiers `.md`, sans fusionner en un seul bloc).
- **Espacement entre contacts :**
  - Attendre **1 minute** après avoir terminé un contact avant de passer au suivant.
  - Après chaque bloc de **5 contacts**, faire une pause de **5 minutes** avant de reprendre.

---

## 2. Vérification Stricte Avant Chaque Envoi
Avant d'envoyer le moindre message à un contact :
1. **Vérifier les doublons :** S'assurer que le numéro n'a pas déjà été contacté dans WhatsApp Web (si une discussion récente avec notre message existe déjà, passer au suivant et marquer comme déjà contacté).
2. **Vérifier l'identité :** Contrôler la correspondance exacte entre **Numéro WhatsApp**, **Prénom/Nom** et **Nom de l'entreprise** dans le fichier `.md`. En cas de doute, ne pas envoyer et signaler à l'utilisateur.
3. **Éviter la répétition Nom/Entreprise :** Si le nom de l'entreprise est identique au nom de la personne (ex. `Kaboré Adama` pour `Adama Kaboré`), ne pas répéter le nom dans la phrase d'accroche.

---

## 3. Gestion des Fichiers & Suivi
- **Fichier en cours :** `messages_50_entreprises.md` (il reste les contacts `#30` à `#37`, soit 8 contacts).
- **Lot suivant :** `messages_100_entreprises_lot2.md` (100 contacts vérifiés, à démarrer uniquement une fois `messages_50_entreprises.md` terminé).
- **Mise à jour :** Après chaque bloc envoyé, archiver/marquer les contacts traités dans le fichier `.md` correspondant et noter l'avancement dans `Recap.md` (date et heure).
