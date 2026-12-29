/* BriefReady UI Localization (i18n) System
 * Supports English (default), Tamil, Hindi, Spanish, and French.
 * Preserves existing DOM IDs, backend API values, and dynamic content cleanly.
 */
(function () {
  "use strict";

  const STORAGE_KEY = "briefready_ui_lang";

  const SUPPORTED_LANGS = [
    { code: "en", label: "English", native: "English" },
    { code: "ta", label: "Tamil", native: "தமிழ்" },
    { code: "hi", label: "Hindi", native: "हिन्दी" },
    { code: "es", label: "Spanish", native: "Español" },
    { code: "fr", label: "French", native: "Français" },
  ];

  const DICT = {
    en: {
      "nav.section.marketplace": "MARKETPLACE",
      "nav.section.workspace": "WORKSPACE",
      "nav.section.sections": "SECTIONS",
      "nav.browseProjects": "Browse Projects",
      "nav.teamDash": "Team Dashboard",
      "nav.freelancerDash": "Freelancer Hub",
      "nav.clientDash": "Client Dashboard",
      "nav.ownerDash": "Owner Dashboard",
      "nav.messages": "Messages",
      "nav.adminDash": "Admin Panel",
      "nav.newAnalysis": "New Analysis",
      "nav.workflow": "Client Workflow",
      "nav.history": "Project History",
      "nav.assistant": "BriefReady AI",
      "nav.signIn": "Sign in",
      "nav.signOut": "Out",
      "nav.language": "LANGUAGE",
      "nav.adminLogin": "Admin / Moderation Login",
      "auth.role.user": "User / Freelancer / Team",
      "auth.role.userSub": "Workspace, Proposals & Analysis",
      "auth.role.freelancer": "Freelancer",
      "auth.role.freelancerSub": "Proposals & Delivery",
      "auth.role.client": "Client",
      "auth.role.clientSub": "Shared Briefs & Hiring",
      "auth.role.owner": "Project Owner",
      "auth.role.ownerSub": "Post & Manage",
      "auth.signInTab": "Sign In",
      "auth.registerTab": "Create New Account",
      "auth.fullName": "FULL NAME",
      "auth.email": "EMAIL ADDRESS",
      "auth.password": "PASSWORD",
      "auth.forgotPwd": "Forgot password?",
      "auth.haveResetToken": "Have a reset token?",
      "auth.resetEmailLabel": "RESET PASSWORD EMAIL",
      "auth.sendResetLink": "Send Reset Link",
      "auth.resetTokenLabel": "RESET TOKEN",
      "auth.newPwdLabel": "NEW PASSWORD (MIN 8 CHARS)",
      "auth.updatePwd": "Update Password",
      "auth.guestBtn": "Browse Open Marketplace (Guest)",
      "auth.demoHeading": "DEMO LOGIN CREDENTIALS",
      "auth.demoSub": "Click Autofill to populate the login form, or copy an account's email and password.",
      "auth.autofill": "Autofill",
      "auth.copyEmail": "Copy Email",
      "auth.copyPassword": "Copy Password",
      "auth.adminTitle": "Admin & Moderation Login",
      "auth.adminSub": "Restricted portal for platform administrators. Public registration and demo credentials are disabled.",
      "auth.adminNote": "Admin accounts can only be provisioned securely via CLI (scripts/create_admin.py).",
      "auth.adminSubmit": "Sign in as Admin",
      "auth.err.emailRequired": "Please enter a valid email address.",
      "auth.err.passwordRequired": "Please enter your password.",
      "auth.err.nameShort": "Please enter your full name (at least 2 characters).",
      "auth.err.passwordShort": "Password must be at least 8 characters long.",
      "auth.err.sessionExpired": "Your session has expired. Please sign in again.",
      "auth.err.roleDenied": "You do not have permission to open this dashboard.",
      "auth.status.signingIn": "Signing in…",
      "auth.status.creating": "Creating account…",
      "dash.refresh": "↻ Refresh",
      "dash.team.eyebrow": "TEAM / USER WORKSPACE",
      "dash.team.title": "Team Dashboard",
      "dash.team.sub": "Manage project requirement analyses, review shared client briefs, track clarification workflows, and collaborate cleanly.",
      "dash.owner.eyebrow": "PROJECT OWNER COMMAND CENTER",
      "dash.owner.title": "Owner Dashboard",
      "dash.owner.sub": "Create and publish marketplace listings, evaluate proposals, hire freelancers, track milestones, and oversee payments.",
      "dash.client.eyebrow": "CLIENT COMMAND CENTER",
      "dash.client.title": "Client Dashboard",
      "dash.freelancer.eyebrow": "FREELANCER WORKSPACE",
      "dash.freelancer.title": "Freelancer Hub",
      "dash.admin.eyebrow": "PLATFORM MODERATION & ANALYTICS",
      "dash.admin.title": "Admin Dashboard",
    },
    ta: {
      "nav.section.marketplace": "சந்தை",
      "nav.section.workspace": "பணியிடம்",
      "nav.section.sections": "பிரிவுகள்",
      "nav.browseProjects": "திட்டங்களைப் பார்",
      "nav.teamDash": "குழு டாஷ்போர்டு",
      "nav.freelancerDash": "ஃப்ரீலான்சர் மையம்",
      "nav.clientDash": "கிளையன்ட் டாஷ்போர்டு",
      "nav.ownerDash": "உரிமையாளர் டாஷ்போர்டு",
      "nav.messages": "செய்திகள்",
      "nav.adminDash": "நிர்வாகப் பலகை",
      "nav.newAnalysis": "புதிய பகுப்பாய்வு",
      "nav.workflow": "கிளையன்ட் பணிப்பாய்வு",
      "nav.history": "திட்ட வரலாறு",
      "nav.assistant": "BriefReady AI",
      "nav.signIn": "உள்நுழை",
      "nav.signOut": "வெளியேறு",
      "nav.language": "மொழி",
      "nav.adminLogin": "நிர்வாகி / கண்காணிப்பு உள்நுழைவு",
      "auth.role.user": "பயனர் / ஃப்ரீலான்சர் / குழு",
      "auth.role.userSub": "பணித்தளம், முன்மொழிவு & பகுப்பாய்வு",
      "auth.role.freelancer": "ஃப்ரீலான்சர்",
      "auth.role.freelancerSub": "முன்மொழிவுகள் & பணி",
      "auth.role.client": "கிளையன்ட்",
      "auth.role.clientSub": "பகிரப்பட்ட சுருக்கங்கள்",
      "auth.role.owner": "திட்ட உரிமையாளர்",
      "auth.role.ownerSub": "பதிவிடு & நிர்வகி",
      "auth.signInTab": "உள்நுழை",
      "auth.registerTab": "புதிய கணக்கு உருவாக்கு",
      "auth.fullName": "முழு பெயர்",
      "auth.email": "மின்னஞ்சல் முகவரி",
      "auth.password": "கடவுச்சொல்",
      "auth.forgotPwd": "கடவுச்சொல் மறந்ததா?",
      "auth.haveResetToken": "மீட்டமைப்பு குறியீடு உள்ளதா?",
      "auth.resetEmailLabel": "மீட்டமைப்பு மின்னஞ்சல்",
      "auth.sendResetLink": "மீட்டமைப்பு இணைப்பு அனுப்பு",
      "auth.resetTokenLabel": "மீட்டமைப்பு குறியீடு",
      "auth.newPwdLabel": "புதிய கடவுச்சொல் (குறைந்தது 8 எழுத்துகள்)",
      "auth.updatePwd": "கடவுச்சொல்லைப் புதுப்பி",
      "auth.guestBtn": "விருந்தினராக சந்தையைப் பார்",
      "auth.demoHeading": "டெமோ உள்நுழைவு விவரங்கள்",
      "auth.demoSub": "உள்நுழைவு படிவத்தை நிரப்ப Autofill அழுத்தவும், அல்லது மின்னஞ்சல் மற்றும் கடவுச்சொல்லை நகலெடுக்கவும்.",
      "auth.autofill": "தானாக நிரப்பு",
      "auth.copyEmail": "மின்னஞ்சல் நகல்",
      "auth.copyPassword": "கடவுச்சொல் நகல்",
      "auth.adminTitle": "நிர்வாகி & கண்காணிப்பு உள்நுழைவு",
      "auth.adminSub": "தள நிர்வாகிகளுக்கான பாதுகாப்பான உள்நுழைவு. பொது பதிவு மற்றும் டெமோ கணக்குகள் முடக்கப்பட்டுள்ளன.",
      "auth.adminNote": "நிர்வாகி கணக்குகள் CLI (scripts/create_admin.py) வழியாக மட்டுமே உருவாக்கப்படும்.",
      "auth.adminSubmit": "நிர்வாகியாக உள்நுழை",
      "auth.err.emailRequired": "சரியான மின்னஞ்சல் முகவரியை உள்ளிடவும்.",
      "auth.err.passwordRequired": "உங்கள் கடவுச்சொல்லை உள்ளிடவும்.",
      "auth.err.nameShort": "உங்கள் முழு பெயரை உள்ளிடவும் (குறைந்தது 2 எழுத்துகள்).",
      "auth.err.passwordShort": "கடவுச்சொல் குறைந்தது 8 எழுத்துகள் இருக்க வேண்டும்.",
      "auth.err.sessionExpired": "உங்கள் அமர்வு காலாவதியானது. மீண்டும் உள்நுழையவும்.",
      "auth.err.roleDenied": "இந்த டாஷ்போர்டைத் திறக்க உங்களுக்கு அனுமதி இல்லை.",
      "auth.status.signingIn": "உள்நுழைகிறது…",
      "auth.status.creating": "கணக்கு உருவாகிறது…",
      "dash.refresh": "↻ புதுப்பி",
      "dash.team.eyebrow": "குழு / பயனர் பணியிடம்",
      "dash.team.title": "குழு டாஷ்போர்டு",
      "dash.team.sub": "திட்ட தேவைப் பகுப்பாய்வுகளை நிர்வகித்து, கிளையன்ட் சுருக்கங்களையும் தெளிவுபடுத்தல் பணிப்பாய்வுகளையும் கண்காணிக்கவும்.",
      "dash.owner.eyebrow": "திட்ட உரிமையாளர் கட்டுப்பாட்டு மையம்",
      "dash.owner.title": "உரிமையாளர் டாஷ்போர்டு",
      "dash.owner.sub": "திட்டங்களைப் பதிவிட்டு, முன்மொழிவுகளை மதிப்பிட்டு, ஃப்ரீலான்சர்களைத் தேர்ந்தெடுத்து மைல்கற்களைக் கண்காணிக்கவும்.",
      "dash.client.eyebrow": "கிளையன்ட் கட்டுப்பாட்டு மையம்",
      "dash.client.title": "கிளையன்ட் டாஷ்போர்டு",
      "dash.freelancer.eyebrow": "ஃப்ரீலான்சர் பணியிடம்",
      "dash.freelancer.title": "ஃப்ரீலான்சர் மையம்",
      "dash.admin.eyebrow": "தளக் கண்காணிப்பு & பகுப்பாய்வு",
      "dash.admin.title": "நிர்வாக டாஷ்போர்டு",
    },
    hi: {
      "nav.section.marketplace": "मार्केटप्लेस",
      "nav.section.workspace": "वर्कस्पेस",
      "nav.section.sections": "अनुभाग",
      "nav.browseProjects": "प्रोजेक्ट ब्राउज़ करें",
      "nav.teamDash": "टीम डैशबोर्ड",
      "nav.freelancerDash": "फ्रीलांसर हब",
      "nav.clientDash": "क्लाइंट डैशबोर्ड",
      "nav.ownerDash": "प्रोजेक्ट ओनर डैशबोर्ड",
      "nav.messages": "संदेश",
      "nav.adminDash": "एडमिन पैनल",
      "nav.newAnalysis": "नया विश्लेषण",
      "nav.workflow": "क्लाइंट वर्कफ़्लो",
      "nav.history": "प्रोजेक्ट इतिहास",
      "nav.assistant": "BriefReady AI",
      "nav.signIn": "साइन इन",
      "nav.signOut": "बाहर",
      "nav.language": "भाषा",
      "nav.adminLogin": "एडमिन / मॉडरेशन लॉगिन",
      "auth.role.user": "यूज़र / फ्रीलांसर / टीम",
      "auth.role.userSub": "वर्कस्पेस, प्रस्ताव और विश्लेषण",
      "auth.role.freelancer": "फ्रीलांसर",
      "auth.role.freelancerSub": "प्रस्ताव और डिलीवरी",
      "auth.role.client": "क्लाइंट",
      "auth.role.clientSub": "साझा ब्रीफ़",
      "auth.role.owner": "प्रोजेक्ट ओनर",
      "auth.role.ownerSub": "पोस्ट और प्रबंधन",
      "auth.signInTab": "साइन इन",
      "auth.registerTab": "नया खाता बनाएँ",
      "auth.fullName": "पूरा नाम",
      "auth.email": "ईमेल पता",
      "auth.password": "पासवर्ड",
      "auth.forgotPwd": "पासवर्ड भूल गए?",
      "auth.haveResetToken": "रीसेट टोकन है?",
      "auth.resetEmailLabel": "रीसेट पासवर्ड ईमेल",
      "auth.sendResetLink": "रीसेट लिंक भेजें",
      "auth.resetTokenLabel": "रीसेट टोकन",
      "auth.newPwdLabel": "नया पासवर्ड (न्यूनतम 8 अक्षर)",
      "auth.updatePwd": "पासवर्ड अपडेट करें",
      "auth.guestBtn": "गेस्ट के रूप में मार्केटप्लेस देखें",
      "auth.demoHeading": "डेमो लॉगिन विवरण",
      "auth.demoSub": "फॉर्म भरने के लिए Autofill पर क्लिक करें या ईमेल और पासवर्ड कॉपी करें।",
      "auth.autofill": "ऑटोफिल",
      "auth.copyEmail": "ईमेल कॉपी",
      "auth.copyPassword": "पासवर्ड कॉपी",
      "auth.adminTitle": "एडमिन और मॉडरेशन लॉगिन",
      "auth.adminSub": "प्लेटफ़ॉर्म प्रशासकों के लिए प्रतिबंधित पोर्टल। सार्वजनिक पंजीकरण और डेमो क्रेडेंशियल बंद हैं।",
      "auth.adminNote": "एडमिन खाते केवल CLI (scripts/create_admin.py) द्वारा सुरक्षित रूप से बनाए जाते हैं।",
      "auth.adminSubmit": "एडमिन के रूप में साइन इन करें",
      "auth.err.emailRequired": "कृपया एक मान्य ईमेल पता दर्ज करें।",
      "auth.err.passwordRequired": "कृपया अपना पासवर्ड दर्ज करें।",
      "auth.err.nameShort": "कृपया अपना पूरा नाम दर्ज करें (कम से कम 2 अक्षर)।",
      "auth.err.passwordShort": "पासवर्ड कम से कम 8 अक्षरों का होना चाहिए।",
      "auth.err.sessionExpired": "आपका सत्र समाप्त हो गया है। कृपया पुनः साइन इन करें।",
      "auth.err.roleDenied": "आपको इस डैशबोर्ड को खोलने की अनुमति नहीं है।",
      "auth.status.signingIn": "साइन इन हो रहा है…",
      "auth.status.creating": "खाता बन रहा है…",
      "dash.refresh": "↻ रिफ्रेश",
      "dash.team.eyebrow": "टीम / यूज़र वर्कस्पेस",
      "dash.team.title": "टीम डैशबोर्ड",
      "dash.team.sub": "प्रोजेक्ट आवश्यकताओं का विश्लेषण करें, साझा ब्रीफ़ देखें और स्पष्टीकरण वर्कफ़्लो ट्रैक करें।",
      "dash.owner.eyebrow": "प्रोजेक्ट ओनर कंट्रोल सेंटर",
      "dash.owner.title": "ओनर डैशबोर्ड",
      "dash.owner.sub": "प्रोजेक्ट प्रकाशित करें, प्रस्तावों की तुलना करें, फ्रीलांसर चुनें और माइलस्टोन ट्रैक करें।",
      "dash.client.eyebrow": "क्लाइंट कंट्रोल सेंटर",
      "dash.client.title": "क्लाइंट डैशबोर्ड",
      "dash.freelancer.eyebrow": "फ्रीलांसर वर्कस्पेस",
      "dash.freelancer.title": "फ्रीलांसर हब",
      "dash.admin.eyebrow": "प्लेटफ़ॉर्म मॉडरेशन व विश्लेषण",
      "dash.admin.title": "एडमिन डैशबोर्ड",
    },
    es: {
      "nav.section.marketplace": "MERCADO",
      "nav.section.workspace": "ESPACIO",
      "nav.section.sections": "SECCIONES",
      "nav.browseProjects": "Explorar Proyectos",
      "nav.teamDash": "Panel de Equipo",
      "nav.freelancerDash": "Centro Freelancer",
      "nav.clientDash": "Panel de Cliente",
      "nav.ownerDash": "Panel del Propietario",
      "nav.messages": "Mensajes",
      "nav.adminDash": "Panel Admin",
      "nav.newAnalysis": "Nuevo Análisis",
      "nav.workflow": "Flujo Cliente",
      "nav.history": "Historial",
      "nav.assistant": "BriefReady AI",
      "nav.signIn": "Iniciar sesión",
      "nav.signOut": "Salir",
      "nav.language": "IDIOMA",
      "nav.adminLogin": "Acceso Admin / Moderación",
      "auth.role.user": "Usuario / Freelancer / Equipo",
      "auth.role.userSub": "Espacio, Propuestas y Análisis",
      "auth.role.freelancer": "Freelancer",
      "auth.role.freelancerSub": "Propuestas y Entrega",
      "auth.role.client": "Cliente",
      "auth.role.clientSub": "Briefs Compartidos",
      "auth.role.owner": "Propietario",
      "auth.role.ownerSub": "Publicar y Gestionar",
      "auth.signInTab": "Iniciar Sesión",
      "auth.registerTab": "Crear Cuenta",
      "auth.fullName": "NOMBRE COMPLETO",
      "auth.email": "CORREO ELECTRÓNICO",
      "auth.password": "CONTRASEÑA",
      "auth.forgotPwd": "¿Olvidaste tu contraseña?",
      "auth.haveResetToken": "¿Tienes un token de restablecimiento?",
      "auth.resetEmailLabel": "CORREO PARA RESTABLECER",
      "auth.sendResetLink": "Enviar enlace",
      "auth.resetTokenLabel": "TOKEN DE RESTABLECIMIENTO",
      "auth.newPwdLabel": "NUEVA CONTRASEÑA (MÍN. 8)",
      "auth.updatePwd": "Actualizar contraseña",
      "auth.guestBtn": "Explorar Mercado (Invitado)",
      "auth.demoHeading": "CREDENCIALES DEMO",
      "auth.demoSub": "Pulsa Autocompletar o copia el correo y la contraseña.",
      "auth.autofill": "Autocompletar",
      "auth.copyEmail": "Copiar Correo",
      "auth.copyPassword": "Copiar Clave",
      "auth.adminTitle": "Acceso Admin y Moderación",
      "auth.adminSub": "Portal restringido para administradores. Registro público y cuentas demo deshabilitados.",
      "auth.adminNote": "Las cuentas de administrador solo se crean mediante CLI (scripts/create_admin.py).",
      "auth.adminSubmit": "Entrar como Admin",
      "auth.err.emailRequired": "Introduce un correo electrónico válido.",
      "auth.err.passwordRequired": "Introduce tu contraseña.",
      "auth.err.nameShort": "Introduce tu nombre completo (mín. 2 caracteres).",
      "auth.err.passwordShort": "La contraseña debe tener al menos 8 caracteres.",
      "auth.err.sessionExpired": "Tu sesión ha expirado. Inicia sesión de nuevo.",
      "auth.err.roleDenied": "No tienes permiso para abrir este panel.",
      "auth.status.signingIn": "Iniciando sesión…",
      "auth.status.creating": "Creando cuenta…",
      "dash.refresh": "↻ Actualizar",
      "dash.team.eyebrow": "ESPACIO DE EQUIPO / USUARIO",
      "dash.team.title": "Panel de Equipo",
      "dash.team.sub": "Gestiona análisis de requisitos, briefs compartidos y flujos de aclaración.",
      "dash.owner.eyebrow": "CENTRO DEL PROPIETARIO",
      "dash.owner.title": "Panel del Propietario",
      "dash.owner.sub": "Publica proyectos, compara propuestas, contrata freelancers y supervisa hitos.",
      "dash.client.eyebrow": "CENTRO DE CLIENTE",
      "dash.client.title": "Panel de Cliente",
      "dash.freelancer.eyebrow": "ESPACIO FREELANCER",
      "dash.freelancer.title": "Centro Freelancer",
      "dash.admin.eyebrow": "MODERACIÓN Y ANALÍTICA",
      "dash.admin.title": "Panel Admin",
    },
    fr: {
      "nav.section.marketplace": "PLACE DE MARCHÉ",
      "nav.section.workspace": "ESPACE",
      "nav.section.sections": "SECTIONS",
      "nav.browseProjects": "Parcourir les Projets",
      "nav.teamDash": "Tableau Équipe",
      "nav.freelancerDash": "Espace Freelance",
      "nav.clientDash": "Tableau Client",
      "nav.ownerDash": "Tableau Propriétaire",
      "nav.messages": "Messages",
      "nav.adminDash": "Panneau Admin",
      "nav.newAnalysis": "Nouvelle Analyse",
      "nav.workflow": "Flux Client",
      "nav.history": "Historique",
      "nav.assistant": "BriefReady AI",
      "nav.signIn": "Connexion",
      "nav.signOut": "Sortir",
      "nav.language": "LANGUE",
      "nav.adminLogin": "Connexion Admin / Modération",
      "auth.role.user": "Utilisateur / Freelance / Équipe",
      "auth.role.userSub": "Espace, Propositions & Analyse",
      "auth.role.freelancer": "Freelance",
      "auth.role.freelancerSub": "Propositions & Livraison",
      "auth.role.client": "Client",
      "auth.role.clientSub": "Briefs Partagés",
      "auth.role.owner": "Propriétaire",
      "auth.role.ownerSub": "Publier & Gérer",
      "auth.signInTab": "Connexion",
      "auth.registerTab": "Créer un Compte",
      "auth.fullName": "NOM COMPLET",
      "auth.email": "ADRESSE E-MAIL",
      "auth.password": "MOT DE PASSE",
      "auth.forgotPwd": "Mot de passe oublié ?",
      "auth.haveResetToken": "Jeton de réinitialisation ?",
      "auth.resetEmailLabel": "E-MAIL DE RÉINITIALISATION",
      "auth.sendResetLink": "Envoyer le lien",
      "auth.resetTokenLabel": "JETON DE RÉINITIALISATION",
      "auth.newPwdLabel": "NOUVEAU MOT DE PASSE (MIN. 8)",
      "auth.updatePwd": "Mettre à jour",
      "auth.guestBtn": "Parcourir en invité",
      "auth.demoHeading": "IDENTIFIANTS DÉMO",
      "auth.demoSub": "Cliquez sur Remplir ou copiez l'e-mail et le mot de passe.",
      "auth.autofill": "Remplir",
      "auth.copyEmail": "Copier E-mail",
      "auth.copyPassword": "Copier Mot de passe",
      "auth.adminTitle": "Connexion Admin & Modération",
      "auth.adminSub": "Portail réservé aux administrateurs. Inscription publique et démo désactivées.",
      "auth.adminNote": "Les comptes admin sont créés uniquement via CLI (scripts/create_admin.py).",
      "auth.adminSubmit": "Connexion Admin",
      "auth.err.emailRequired": "Veuillez saisir une adresse e-mail valide.",
      "auth.err.passwordRequired": "Veuillez saisir votre mot de passe.",
      "auth.err.nameShort": "Veuillez saisir votre nom complet (min. 2 caractères).",
      "auth.err.passwordShort": "Le mot de passe doit contenir au moins 8 caractères.",
      "auth.err.sessionExpired": "Votre session a expiré. Veuillez vous reconnecter.",
      "auth.err.roleDenied": "Vous n'avez pas l'autorisation d'ouvrir ce tableau.",
      "auth.status.signingIn": "Connexion…",
      "auth.status.creating": "Création du compte…",
      "dash.refresh": "↻ Actualiser",
      "dash.team.eyebrow": "ESPACE ÉQUIPE / UTILISATEUR",
      "dash.team.title": "Tableau Équipe",
      "dash.team.sub": "Gérez vos analyses d'exigences, briefs partagés et flux de clarification.",
      "dash.owner.eyebrow": "CENTRE PROPRIÉTAIRE DE PROJET",
      "dash.owner.title": "Tableau Propriétaire",
      "dash.owner.sub": "Publiez des projets, comparez les propositions, recrutez et suivez les jalons.",
      "dash.client.eyebrow": "CENTRE CLIENT",
      "dash.client.title": "Tableau Client",
      "dash.freelancer.eyebrow": "ESPACE FREELANCE",
      "dash.freelancer.title": "Espace Freelance",
      "dash.admin.eyebrow": "MODÉRATION & ANALYTIQUE",
      "dash.admin.title": "Tableau Admin",
    },
  };

  let currentLang = "en";
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved && DICT[saved]) currentLang = saved;
  } catch (_) {}

  function t(key, fallback) {
    const table = DICT[currentLang] || DICT.en;
    if (Object.prototype.hasOwnProperty.call(table, key)) return table[key];
    if (Object.prototype.hasOwnProperty.call(DICT.en, key)) return DICT.en[key];
    return fallback !== undefined ? fallback : key;
  }

  function applyTranslations(root = document) {
    document.documentElement.lang = currentLang;
    root.querySelectorAll("[data-i18n]").forEach((el) => {
      const key = el.getAttribute("data-i18n");
      const val = t(key, "");
      if (val) el.textContent = val;
    });
    root.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
      const key = el.getAttribute("data-i18n-placeholder");
      const val = t(key, "");
      if (val) el.setAttribute("placeholder", val);
    });
    root.querySelectorAll("[data-i18n-aria]").forEach((el) => {
      const key = el.getAttribute("data-i18n-aria");
      const val = t(key, "");
      if (val) el.setAttribute("aria-label", val);
    });
    document.querySelectorAll(".ui-lang-select").forEach((sel) => {
      if (sel.value !== currentLang) sel.value = currentLang;
    });
  }

  function setLanguage(lang) {
    if (!DICT[lang]) return currentLang;
    currentLang = lang;
    try {
      localStorage.setItem(STORAGE_KEY, lang);
    } catch (_) {}
    applyTranslations();
    window.dispatchEvent(new CustomEvent("briefready:langchange", { detail: { lang } }));
    return currentLang;
  }

  function init() {
    document.querySelectorAll(".ui-lang-select").forEach((sel) => {
      if (!sel.options.length) {
        SUPPORTED_LANGS.forEach((l) => {
          const opt = document.createElement("option");
          opt.value = l.code;
          opt.textContent = l.native;
          sel.appendChild(opt);
        });
      }
      sel.value = currentLang;
      sel.addEventListener("change", () => setLanguage(sel.value));
    });
    applyTranslations();
  }

  window.BriefReadyI18n = {
    t,
    setLanguage,
    getLanguage: () => currentLang,
    applyTranslations,
    init,
    SUPPORTED_LANGS,
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
