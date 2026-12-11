"""Bloc 2, étape 1 : créer un administrateur.

AUCUNE route de l'API ne crée d'admin ni ne change un rôle. Il faut un accès au serveur (shell
et fichier de base) : un attaquant qui n'a que l'API ne peut pas devenir admin.

Usage : python -m app.create_admin admin2@miamzy.test "Admin 2"     (le mot de passe est demandé, sans écho)
"""
import getpass
import sqlite3
import sys

from . import config, db, security


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    email, display_name = sys.argv[1].strip().lower(), sys.argv[2]
    password = getpass.getpass("Mot de passe : ")
    if len(password) < config.PASSWORD_MIN_LENGTH:
        print(f"Mot de passe trop court ({config.PASSWORD_MIN_LENGTH} caractères minimum).")
        return 1
    if getpass.getpass("Confirmation : ") != password:
        print("Les deux mots de passe diffèrent.")
        return 1
    conn = db.connect()
    try:
        conn.execute(
            "INSERT INTO users (display_name, email, phone, password_hash, role, created_at) "
            "VALUES (?, ?, NULL, ?, 'admin', ?)",
            (display_name, email, security.hash_password(password), db.utc_now_iso()),
        )
    except sqlite3.IntegrityError:
        print("Un compte existe déjà avec cet e-mail.")
        return 1
    finally:
        conn.close()
    print(f"Administrateur créé : {email}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
