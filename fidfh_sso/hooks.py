app_name = "fidfh_sso"
app_title = "FIDFH SSO"
app_publisher = "FIDFH"
app_description = "Connexion directe au fournisseur d'identité, rôles issus de ses groupes"

# Nom du Social Login Key vers lequel part un visiteur qui demande /login, et
# dont les groupes sont lus à la connexion. Un réglage de site « sso_provider »
# le remplace.
sso_provider = "keycloak"

# Un visiteur qui demande /login ou la page d'accueil part vers le fournisseur.
before_request = ["fidfh_sso.sso_redirect.redirect_to_sso"]

# Après chaque migrate, la clé de connexion et host_name reprennent la valeur de
# l'environnement du conteneur (fidfh_sso.setup_oidc).
after_migrate = ["fidfh_sso.setup_oidc.setup"]

# Les groupes du fournisseur deviennent des Role Profile (fidfh_sso.roles).
# C'est le hook qui reçoit les claims de la connexion ; on_session_creation
# n'en reçoit pas. Avant, un compte qui n'appartient à aucun groupe requis ne
# se connecte pas (fidfh_sso.access) : l'exception arrête Frappe avant
# l'ouverture de la session.
on_social_login = [
	"fidfh_sso.access.refuse_without_group",
	"fidfh_sso.roles.sync_role_profiles",
]

# Après une déconnexion, les pages à départ direct s'affichent pendant une
# minute au lieu de repartir vers le fournisseur ; et, quand le site le
# demande (« sso_logout_end_session »), la session du fournisseur se ferme.
on_logout = ["fidfh_sso.sso_redirect.note_logout"]
after_request = ["fidfh_sso.sso_redirect.mark_on_response"]
