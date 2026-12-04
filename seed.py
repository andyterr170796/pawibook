"""Datos iniciales: cuenta administradora y datos de demostración (solo si la base está vacía).

Los negocios, teléfonos y correos de la demo son ficticios. Los parques son lugares públicos reales de Lima
con coordenadas aproximadas.
"""
import os
import secrets
from datetime import date, datetime, timedelta

from sqlalchemy.exc import IntegrityError

from models import (
    Anuncio, Comentario, EnvioFormulario, Evento, Lugar, MascotaAdopcion, MeGusta, Notificacion, Perfil, Producto,
    Publicacion, ReportePerdido, SessionLocal, Seguimiento, SolicitudAdopcion, Usuario,
)
from utilidades import BASE_DIR, hash_password, nacimiento_desde_edad

DEMO_EMAIL = "demo@pawibook.demo"
APELLIDO_DEMO = "Rivera"  # «Familia Rivera» en Rocky y Mishi (ficticio)
# Las cuentas demo no tienen una contraseña conocida (el código es público): la cuenta demo se usa con el
# botón "Explorar con la cuenta demo" y las cuentas "Vecinos" y "Negocios" solo son dueñas de los datos.

# Restaurantes pet friendly ficticios (cuenta "Negocios Pawibook (demo)")
RESTAURANTES_DEMO = [
    ("cafe-huellitas", dict(
        nombre="Café Huellitas", verificada=True, direccion="Jr. Los Cedros 315, Barranco", distrito="Barranco",
        lat=-12.1478, lng=-77.0212, horario="Mar–Dom 8:00–20:00", telefono="+51 999 000 108",
        email_contacto="hola@cafehuellitas.demo", tags="terraza,agua,menu,grandes",
        descripcion="Café de especialidad con terraza pet friendly. Tenemos puppuccino y galletas caseras para "
                    "perros. Perfil de demostración.")),
    ("terraza-perruna", dict(
        nombre="La Terraza Perruna", direccion="Calle Los Tulipanes 180, Miraflores", distrito="Miraflores",
        lat=-12.1232, lng=-77.0318, horario="Lun–Dom 12:00–23:00", telefono="+51 999 000 109",
        tags="terraza,agua,grandes",
        descripcion="Cocina criolla y parrillas con una terraza amplia y con sombra. Bebederos para tus mascotas. "
                    "Perfil de demostración.")),
    ("pizzeria-cola-feliz", dict(
        nombre="Pizzería Cola Feliz", direccion="Av. Las Camelias 950, San Isidro", distrito="San Isidro",
        lat=-12.1008, lng=-77.0337, horario="Mar–Dom 18:00–23:30", telefono="+51 999 000 110",
        tags="interior,agua,menu,gatos",
        descripcion="Pizzas al horno de leña. Las mascotas son bienvenidas también dentro del local y tenemos "
                    "snacks para perros. Perfil de demostración.")),
]
POST_CAFE = ("☕🐶 Este domingo: brunch pet friendly en nuestra terraza. Puppuccino gratis para los peludos que "
             "vengan con su familia.")

# Mascotas en adopción del refugio demo "segunda-oportunidad" (edad en meses)
REQUISITOS_DEMO = ("Mayor de edad con DNI. Visita al hogar y seguimiento los primeros meses. Compromiso de "
                   "esterilización y vacunas al día.")
ADOPCIONES_DEMO = [
    dict(nombre="Chocolate", especie="perro", raza="Mestizo", sexo="macho", meses=30, tamano="mediano",
         vacunado=True, desparasitado=True, esterilizado=True,
         descripcion="Lo rescatamos de la calle en Chorrillos. Es tranquilo, ama las siestas al sol y se lleva bien "
                     "con otros perros. Ideal para una familia que pueda sacarlo a pasear todos los días."),
    dict(nombre="Nala", especie="gato", raza="Mestizo", sexo="hembra", meses=8, tamano="pequeno",
         vacunado=True, desparasitado=True, esterilizado=False,
         descripcion="Juguetona y curiosa. La encontramos con sus hermanos en un parque. Usa su arenero desde el "
                     "primer día y le encanta perseguir pelotitas de papel."),
    dict(nombre="Bruno", especie="perro", raza="Labrador mestizo", sexo="macho", meses=62, tamano="grande",
         vacunado=True, desparasitado=True, esterilizado=True,
         descripcion="Adulto noble y obediente: sabe sentarse y dar la pata. Busca una familia con tiempo para "
                     "paseos largos. Los perros adultos son compañeros tranquilos y agradecidos."),
    dict(nombre="Pelusa", especie="gato", raza="Angora mestizo", sexo="hembra", meses=38, tamano="pequeno",
         vacunado=True, desparasitado=True, esterilizado=True,
         descripcion="Tranquila y cariñosa, perfecta para departamento. Prefiere ser la única gata de la casa."),
    dict(nombre="Toffee", especie="perro", raza="Mestizo", sexo="hembra", meses=4, tamano="mediano",
         vacunado=True, desparasitado=True, esterilizado=False,
         descripcion="Cachorrita llena de energía y de amor. Se entrega con compromiso de esterilización a los 6 "
                     "meses."),
    dict(nombre="Copito", especie="conejo", raza="Cabeza de León", sexo="macho", meses=12, tamano="pequeno",
         vacunado=False, desparasitado=True, esterilizado=False,
         descripcion="Rescatado de una venta ilegal. Come heno y verduras frescas y necesita espacio para saltar."),
    dict(nombre="Canela", especie="perro", raza="Mestizo", sexo="hembra", meses=26, tamano="mediano",
         vacunado=True, desparasitado=True, esterilizado=True, estado="adoptado", adoptada_hace_dias=365,
         descripcion="Llegó al refugio muy asustada y hoy es la reina de su casa. ¡Gracias, familia!"),
]
# Catálogo demo: handle -> [(tipo, nombre, descripción, precio en soles sin el símbolo)]
PRODUCTOS_DEMO = {
    "patitas-sanas": [
        ("servicio", "Consulta general", "Evaluación completa, peso y control de vacunas.", "60"),
        ("servicio", "Vacuna antirrábica", "Incluye certificado de vacunación.", "45"),
        ("servicio", "Desparasitación interna", "Según el peso de la mascota.", "Desde 25"),
        ("servicio", "Baño medicado", "Para piel sensible, alergias u hongos.", "70"),
    ],
    "croqueta-feliz": [
        ("producto", "Alimento premium cachorro 3 kg", "Croquetas para razas pequeñas y medianas.", "89"),
        ("producto", "Cama acolchada mediana", "Lavable y antideslizante.", "120"),
        ("producto", "Mordedor de caucho", "Resistente, para perros medianos y grandes.", "35"),
        ("servicio", "Delivery en Lima", "Gratis en pedidos desde S/ 120.", "10"),
    ],
    "segunda-oportunidad": [
        ("producto", "Calendario solidario", "Con fotos de nuestros rescatados. Todo lo recaudado va al refugio.",
         "30"),
        ("servicio", "Voluntariado de fin de semana", "Paseos, baños y mucho cariño. Inscríbete por WhatsApp.",
         "Gratis"),
    ],
}


def _avisos_demo(P: dict, usuario_id: int, hoy: date, ahora: datetime) -> list:
    """Avisos de perdidos/encontrados de la cuenta "Vecinos" (P: perfiles toby, canela y lola)."""
    return [
        ReportePerdido(
            usuario_id=usuario_id, autor_id=P["toby"].id, mascota_id=P["toby"].id, tipo="perdido", nombre="Toby",
            especie="perro", raza="Beagle", sexo="macho", color="Tricolor (blanco, marrón y negro), collar azul con placa",
            fecha=hoy - timedelta(days=2), hora="18:30", distrito="Barranco", referencia="Cerca a la Bajada de Baños",
            lat=-12.151, lng=-77.024, telefono="+51 999 000 201", recompensa="S/ 200", creado=ahora - timedelta(days=2),
            descripcion="Se asustó con unos cohetes y salió corriendo. Es amigable pero asustadizo: si lo ves, llámalo "
                        "por su nombre y ofrécele comida. Aviso de demostración."),
        ReportePerdido(
            usuario_id=usuario_id, autor_id=P["canela"].id, tipo="encontrado", nombre="", especie="gato",
            raza="Mestizo", sexo="hembra", color="Atigrada gris, ojos verdes, sin collar", fecha=hoy - timedelta(days=1),
            hora="08:15", distrito="Miraflores", referencia="Calle Berlín, cerca al Parque Kennedy", lat=-12.121,
            lng=-77.028, telefono="+51 999 000 202", creado=ahora - timedelta(days=1),
            descripcion="Estaba escondida debajo de un auto. Está tranquila y sana; la tenemos en casa temporalmente. "
                        "Aviso de demostración."),
        ReportePerdido(
            usuario_id=usuario_id, autor_id=P["lola"].id, mascota_id=P["lola"].id, tipo="perdido", estado="resuelto",
            nombre="Lola", especie="perro", raza="Bulldog Francés", sexo="hembra", color="Atigrada, orejas paradas",
            fecha=hoy - timedelta(days=16), distrito="Miraflores", referencia="Malecón Cisneros", lat=-12.127,
            lng=-77.037, telefono="+51 999 000 203", creado=ahora - timedelta(days=16),
            resuelto_en=ahora - timedelta(days=14),
            descripcion="¡Gracias a todos los vecinos que compartieron el aviso! Aviso de demostración."),
    ]


def _notificar_avisos_demo(db, rocky: Perfil, avisos: list, ahora: datetime):
    toby, gata = avisos[0], avisos[1]
    db.add(Notificacion(perfil_id=rocky.id, actor_id=toby.mascota_id, tipo="perdido",
                        texto="🚨 Tu amigo Toby se perdió en Barranco. ¿Lo has visto?", enlace=f"/perdidos/{toby.id}",
                        clave=f"aviso:{toby.id}:{rocky.usuario_id}", creado=ahora - timedelta(days=2)))
    db.add(Notificacion(perfil_id=rocky.id, tipo="perdido",
                        texto="🔎 Encontraron una gata en Miraflores. ¿Sabes quién es su familia?",
                        enlace=f"/perdidos/{gata.id}", clave=f"aviso:{gata.id}:{rocky.usuario_id}",
                        creado=ahora - timedelta(days=1)))


def asegurar_admin():
    with SessionLocal() as db:
        if db.query(Usuario.id).filter(Usuario.es_admin.is_(True)).first():
            return
        email = os.getenv("PAWIBOOK_ADMIN_EMAIL", "admin@pawibook.local").strip().lower()
        password = os.getenv("PAWIBOOK_ADMIN_PASSWORD", "").strip()
        generada = not password
        if generada:
            password = secrets.token_urlsafe(9)
        existente = db.query(Usuario).filter(Usuario.email == email).first()
        if existente:
            existente.es_admin = True
        else:
            db.add(Usuario(nombre="Administrador Pawibook", email=email, password_hash=hash_password(password),
                           es_admin=True))
        db.commit()
        if not existente:
            print(f"\n  Cuenta administradora creada: {email}")
            if generada:
                ruta = os.path.join(BASE_DIR, "credenciales_admin.txt")
                with open(ruta, "w", encoding="utf-8") as f:
                    f.write(f"Pawibook - cuenta administradora\nCorreo: {email}\nContraseña: {password}\n")
                print(f"  Contraseña generada y guardada en: credenciales_admin.txt\n")


# ---------------------------------------------------------------- cuenta oficial «Pawibook»
# Perfil de la cuenta administradora: el admin publica más consejos desde Pawibook Negocios. Sus publicaciones
# salen en el inicio de todas las familias (main.ids_oficiales). {url} = dirección pública de la web.
DESCRIPCION_OFICIAL = ("Cuenta oficial de Pawibook 🐾 Consejos para cuidar a tu amigo, novedades de la web y trivias "
                       "de mascotas. Nuestros consejos son generales: ante cualquier duda de salud, consulta a tu "
                       "veterinario.")
CONSEJOS_OFICIALES = [  # del más antiguo al más nuevo (el último queda arriba del inicio)
    "💉 Vacunas y desparasitación al día = más años juntos.\n\n"
    "Pídele a tu veterinario el calendario de tu mascota (cada especie y cada edad tiene el suyo), anótalo en el "
    "Calendario de Pawibook y activa la alerta: te avisamos antes de cada cita.\n\n"
    "Tip: tómale una foto a su cartilla de vacunas para tenerla siempre en el celular 📸\n"
    "{url}/calendario\n#salud #vacunas",

    "🚫 Lo que NUNCA debe comer tu perro o tu gato:\n\n"
    "🍫 Chocolate y café\n🍇 Uvas y pasas\n🧅 Cebolla y ajo (también en salsas y sopas)\n"
    "🍬 Xilitol: chicles y dulces «sin azúcar»\n🦴 Huesos cocidos (se astillan)\n🍺 Alcohol\n\n"
    "Y si tienes gato, cuidado con los lirios: son muy tóxicos para ellos. Si comió algo de esta lista, llama a tu "
    "veterinario de inmediato.\n#alimentacion",

    "🎆 Se vienen Navidad y Año Nuevo, y con ellas los cohetes: son las noches en que más mascotas se pierden.\n\n"
    "✅ Ponle una placa con tu teléfono y ten fotos recientes a la mano.\n"
    "✅ Cierra puertas y ventanas antes de medianoche y prepárale un rincón tranquilo con su cama y música suave.\n"
    "✅ No lo regañes si tiene miedo: acompáñalo con calma.\n"
    "✅ Sácalo a pasear temprano y siempre con correa.\n\n"
    "Si aun así se escapa, publica un aviso en Perdidos y encontrados: Pawibook avisa al instante a tus vecinos y "
    "amigos.\n{url}/perdidos\n#FiestasSinMiedo",

    "☀️ Llega el verano: cuida a tu amigo del calor.\n\n"
    "💧 Agua fresca siempre, también en los paseos.\n"
    "🐾 Pasea temprano o al atardecer. Pon el dorso de tu mano en la pista 7 segundos: si te quema, también quema "
    "sus almohadillas.\n"
    "🚗 Nunca lo dejes en el auto, ni «un ratito».\n"
    "🐶 Los de hocico chato (bulldog, pug, shih tzu) y los perros mayores sufren más con el calor.\n\n"
    "Jadeo muy fuerte, babeo o decaimiento pueden ser un golpe de calor: llévalo a la sombra, refréscalo con agua "
    "fresca (no helada) y corre al veterinario.\n#verano",

    "🎾 Una mascota que juega es una mascota feliz (y con menos travesuras 😉). Ideas para cada especie:\n\n"
    "🐶 Perros: paseos diarios y juegos de olfato: esconde premios por la casa.\n"
    "🐱 Gatos: 2 o 3 ratos cortos de juego con una caña al día y lugares altos para mirar.\n"
    "🐰 Conejos y cuyes: tiempo fuera de la jaula, túneles y heno ilimitado.\n"
    "🐦 Aves: juguetes para picotear y tiempo fuera de la jaula, con las ventanas cerradas.\n\n"
    "¿Y tú, cuánto sabes de tu especie favorita? Ponte a prueba en la nueva trivia de Pawibook 🧠\n"
    "{url}/trivia\n#juego #trivia",
]


# Comunicados de la cuenta oficial: se publican solos, una vez, al iniciar la web (main.inicializar), solo entre su
# fecha y DIAS_COMUNICADO días después (una base nueva no recibe comunicados viejos). La marca «comunicado:<clave>»
# en EnvioFormulario evita repetirlo, aunque el admin lo borre. (clave, fecha, imagen o None, texto; {url} = web)
DIAS_COMUNICADO = 3
COMUNICADOS_OFICIALES = [
    ("push", date(2026, 12, 4), "/static/img/comunicados/activa-notificaciones.webp",
     "🔔 ¡Ahora Pawibook te avisa aunque no lo tengas abierto!\n\n"
     "Como en WhatsApp: te llega un aviso cuando alguien comenta o le da me gusta a tu mascota, cuando una familia "
     "empieza a seguirla, cuando te escriben en el chat de la familia de tu mascota, cuando se acerca una vacuna o "
     "cita de tu calendario o si hay una mascota perdida cerca de ti.\n\n"
     "Cómo activarlas:\n"
     "1️⃣ Toca la campana 🔔 (arriba).\n"
     "2️⃣ Toca «Activar notificaciones».\n"
     "3️⃣ Cuando tu celular o navegador te pregunte, toca «Permitir». ¡Listo!\n\n"
     "📱 En iPhone: abre pawibook.com en Safari, toca Compartir → «Agregar a inicio», entra desde ese ícono y "
     "actívalas ahí.\n"
     "💻 En la computadora funciona igual.\n\n"
     "Se activan en cada celular o computadora que uses. Si algo no funciona, la misma tarjeta te dice qué revisar, "
     "o escríbenos a notificaciones@pawibook.com 🐾\n"
     "{url}/notificaciones\n#novedades"),
]


def publicar_comunicados(url_base: str, hoy: date = None) -> list:
    """Publica como la cuenta oficial los comunicados que toquen hoy y aún no salieron. Devuelve sus claves."""
    hoy = hoy or date.today()
    publicados = []
    with SessionLocal() as db:
        oficial = db.query(Perfil).filter(Perfil.oficial.is_(True)).order_by(Perfil.id).first()
        if not oficial:
            return publicados
        for clave, fecha, imagen, texto in COMUNICADOS_OFICIALES:
            marca = f"comunicado:{clave}"[:40]
            if not fecha <= hoy <= fecha + timedelta(days=DIAS_COMUNICADO):
                continue
            if db.query(EnvioFormulario.id).filter(EnvioFormulario.clave == marca).first():
                continue
            pub = Publicacion(perfil_id=oficial.id, texto=texto.replace("{url}", url_base), imagen=imagen)
            db.add(pub)
            db.flush()
            db.add(EnvioFormulario(clave=marca, usuario_id=oficial.usuario_id,
                                   destino=f"/p/{oficial.handle}#post-{pub.id}"))
            try:
                db.commit()
            except IntegrityError:  # otra copia de la web lo publicó al mismo tiempo
                db.rollback()
                continue
            publicados.append(clave)
    return publicados


def asegurar_cuenta_oficial(url_base: str) -> bool:
    """Crea una sola vez el perfil oficial «Pawibook» (de la cuenta administradora) con sus primeros consejos.
    Si ya existe no lo toca: después lo maneja el admin desde Pawibook Negocios. Devuelve True si lo creó."""
    with SessionLocal() as db:
        if db.query(Perfil.id).filter(Perfil.oficial.is_(True)).first():
            return False
        admin = db.query(Usuario).filter(Usuario.es_admin.is_(True)).order_by(Usuario.id).first()
        if not admin:
            return False
        handle = next(h for h in ("pawibook", "pawibook-oficial", f"pawibook-{secrets.token_hex(3)}")
                      if not db.query(Perfil.id).filter(Perfil.handle == h).first())
        oficial = Perfil(usuario_id=admin.id, tipo="entidad", categoria="otro", handle=handle, nombre="Pawibook",
                         oficial=True, foto="/static/img/icono.png", descripcion=DESCRIPCION_OFICIAL,
                         web=url_base[:250], pais="Perú", ciudad="Lima", mostrar_en_mapa=False)
        db.add(oficial)
        db.flush()
        ahora = datetime.now()
        for i, texto in enumerate(CONSEJOS_OFICIALES):  # en orden: el último queda arriba del inicio
            db.add(Publicacion(perfil_id=oficial.id, texto=texto.replace("{url}", url_base),
                               creado=ahora - timedelta(hours=4 * (len(CONSEJOS_OFICIALES) - 1 - i))))
            db.flush()
        db.commit()
        return True


def _fecha_hace(anios: int, dias_para_cumple: int) -> date:
    """Fecha de nacimiento para que la mascota tenga `anios` y cumpla dentro de `dias_para_cumple` días."""
    hoy = date.today()
    cumple = hoy + timedelta(days=dias_para_cumple)
    try:
        return cumple.replace(year=cumple.year - anios)
    except ValueError:
        return date(cumple.year - anios, 3, 1)


def cargar_demo_si_vacio():
    with SessionLocal() as db:
        if db.query(Perfil.id).first():
            return
        hoy = date.today()
        ahora = datetime.now()

        def usuario(nombre, email):
            u = Usuario(nombre=nombre, email=email, password_hash=hash_password(secrets.token_urlsafe(24)))
            db.add(u)
            db.flush()
            return u

        demo = usuario("Cuenta Demo", DEMO_EMAIL)
        demo.apellido = APELLIDO_DEMO
        vecinos = usuario("Vecinos Pawibook (demo)", "vecinos@pawibook.demo")
        negocios = usuario("Negocios Pawibook (demo)", "negocios@pawibook.demo")

        perfiles = {}

        def mascota(u, clave, **kw):
            p = Perfil(usuario_id=u.id, tipo="mascota", handle=clave, pais="Perú", ciudad="Lima", **kw)
            db.add(p)
            perfiles[clave] = p
            return p

        def entidad(clave, **kw):
            p = Perfil(usuario_id=negocios.id, tipo="entidad", handle=clave, pais="Perú", ciudad="Lima",
                       verificada=kw.pop("verificada", False), **kw)
            db.add(p)
            perfiles[clave] = p
            return p

        # ---------------- mascotas
        mascota(demo, "rocky", nombre="Rocky", especie="perro", raza="Golden Retriever", sexo="macho",
                fecha_nacimiento=_fecha_hace(4, 45), distrito="Miraflores", lat=-12.121, lng=-77.031,
                tags="juguetón,pelota,nadador,playa,parque,glotón", busca_pareja=True,
                descripcion="Soy Rocky, un golden con energía infinita. Me encanta correr por el malecón, "
                            "nadar en la playa y robar medias. Busco amigos para jugar a la pelota los fines de semana.")
        mascota(demo, "mishi", nombre="Mishi", especie="gato", raza="Siamés", sexo="hembra",
                fecha_nacimiento=_fecha_hace(3, 12), distrito="Miraflores", lat=-12.122, lng=-77.029,
                tags="dormilón,mimoso,tranquilo",
                descripcion="Reina de la casa. Duermo 16 horas al día y el resto lo dedico a mirar pájaros por la ventana.")
        mascota(vecinos, "luna", nombre="Luna", especie="perro", raza="Golden Retriever", sexo="hembra",
                fecha_nacimiento=_fecha_hace(3, 2), distrito="San Isidro", lat=-12.098, lng=-77.036,
                tags="cariñoso,paseo,parque,sociable", busca_pareja=True,
                descripcion="Golden dulce y tranquila. Mis paseos favoritos son en El Olivar.")
        mascota(vecinos, "toby", nombre="Toby", especie="perro", raza="Beagle", sexo="macho",
                fecha_nacimiento=_fecha_hace(5, 80), distrito="Barranco", lat=-12.149, lng=-77.021,
                tags="glotón,paseo,corredor", descripcion="Mi nariz me lleva a todas partes. Experto en encontrar galletas.")
        mascota(vecinos, "canela", nombre="Canela", especie="perro", raza="Mestizo", sexo="hembra", edad_aprox=2,
                distrito="Miraflores", lat=-12.118, lng=-77.034, tags="adoptado,juguetón,sociable",
                descripcion="Me adoptaron en una jornada de adopción y ahora tengo la mejor familia. ¡Adopta, no compres!")
        mascota(vecinos, "lola", nombre="Lola", especie="perro", raza="Bulldog Francés", sexo="hembra",
                fecha_nacimiento=_fecha_hace(2, 150), distrito="Miraflores", lat=-12.125, lng=-77.026,
                tags="dormilón,fotogénico,mimoso", descripcion="Pequeña, ruidosa y muy fotogénica.")
        mascota(vecinos, "max", nombre="Max", especie="perro", raza="Pastor Alemán", sexo="macho",
                fecha_nacimiento=_fecha_hace(6, 200), distrito="Lince", lat=-12.086, lng=-77.035,
                tags="guardián,entrenado,paseo", descripcion="Obediente y protector. Me encanta aprender trucos nuevos.")
        mascota(vecinos, "simba", nombre="Simba", especie="gato", raza="Maine Coon", sexo="macho",
                fecha_nacimiento=_fecha_hace(4, 30), distrito="La Molina", lat=-12.084, lng=-76.946,
                tags="tranquilo,cariñoso", busca_pareja=True, descripcion="Gigante gentil de 8 kilos.")
        mascota(vecinos, "nube", nombre="Nube", especie="conejo", raza="Cabeza de León", sexo="hembra",
                fecha_nacimiento=_fecha_hace(1, 60), distrito="San Borja", lat=-12.107, lng=-77.001,
                tags="tímido,glotón", descripcion="Como zanahorias y hago saltitos cuando estoy feliz.")
        mascota(vecinos, "kiwi", nombre="Kiwi", especie="ave", raza="Periquito australiano", sexo="macho",
                fecha_nacimiento=_fecha_hace(2, 3), distrito="Jesús María", lat=-12.073, lng=-77.045,
                tags="sociable", descripcion="Silbo la canción del noticiero y saludo a todos los que llegan.")
        mascota(vecinos, "chispa", nombre="Chispa", especie="perro", raza="Perro sin pelo del Perú", sexo="hembra",
                fecha_nacimiento=_fecha_hace(3, 95), distrito="Pueblo Libre", lat=-12.075, lng=-77.064,
                tags="energético,corredor,paseo", descripcion="Orgullosamente peruana. Mi piel necesita bloqueador en verano.")

        # ---------------- entidades (ficticias)
        entidad("patitas-sanas", nombre="Veterinaria Patitas Sanas", categoria="veterinaria", verificada=True,
                direccion="Calle Los Geranios 245, Miraflores", distrito="Miraflores", lat=-12.1195, lng=-77.0305,
                horario="Lun–Sáb 8:00–20:00 · Dom 9:00–13:00", telefono="+51 999 000 101",
                email_contacto="citas@patitassanas.demo",
                descripcion="Consultas, vacunación, desparasitación, laboratorio y cirugía. Perfil de demostración.")
        entidad("clinica-bigotes", nombre="Clínica Vet Bigotes 24 h", categoria="veterinaria",
                direccion="Av. Las Palmeras 1180, San Isidro", distrito="San Isidro", lat=-12.0975, lng=-77.0320,
                horario="Atención 24 horas", telefono="+51 999 000 102", email_contacto="urgencias@bigotes.demo",
                descripcion="Emergencias las 24 horas, hospitalización y especialistas. Perfil de demostración.")
        entidad("croqueta-feliz", nombre="Tienda Croqueta Feliz", categoria="tienda", verificada=True,
                direccion="Jr. Las Begonias 530, Surquillo", distrito="Surquillo", lat=-12.1130, lng=-77.0190,
                horario="Lun–Dom 9:00–21:00", telefono="+51 999 000 103", email_contacto="ventas@croquetafeliz.demo",
                web="https://example.com", descripcion="Alimento, accesorios y juguetes con delivery. Perfil de demostración.")
        entidad("buen-chico", nombre="Escuela Canina Buen Chico", categoria="entrenamiento",
                direccion="Parque Los Robles, Santiago de Surco", distrito="Santiago de Surco", lat=-12.1350, lng=-76.9950,
                horario="Sáb y Dom 8:00–12:00", telefono="+51 999 000 104",
                descripcion="Obediencia básica, socialización de cachorros y clases grupales. Perfil de demostración.")
        entidad("cola-alegre", nombre="Paseos Cola Alegre", categoria="paseador",
                direccion="Miraflores y San Isidro", distrito="Miraflores", lat=-12.1150, lng=-77.0350,
                horario="Lun–Vie 7:00–19:00", telefono="+51 999 000 105",
                descripcion="Paseos grupales e individuales con reporte y fotos. Perfil de demostración.")
        entidad("segunda-oportunidad", nombre="Refugio Segunda Oportunidad", categoria="refugio", verificada=True,
                direccion="Av. Los Pinos 890, Chorrillos", distrito="Chorrillos", lat=-12.1700, lng=-77.0150,
                horario="Visitas Sáb y Dom 10:00–16:00", telefono="+51 999 000 106",
                email_contacto="adopciones@segundaoportunidad.demo",
                descripcion="Rescatamos, rehabilitamos y damos en adopción responsable a perros y gatos. Perfil de demostración.")
        entidad("patas-unidas", nombre="Fundación Patas Unidas", categoria="caridad",
                direccion="Jesús María", distrito="Jesús María", lat=-12.0760, lng=-77.0480,
                telefono="+51 999 000 107", email_contacto="hola@patasunidas.demo",
                descripcion="ONG que organiza campañas de esterilización a bajo costo y gratuitas. Perfil de demostración.")
        entidad("nutripet", nombre="NutriPet (marca demo)", categoria="marca",
                web="https://example.com", mostrar_en_mapa=False,
                descripcion="Alimento balanceado para perros y gatos. Marca ficticia de demostración.")
        for clave, datos in RESTAURANTES_DEMO:
            entidad(clave, categoria="restaurante", **dict(datos))
        db.flush()

        # ---------------- parques (lugares públicos reales, coordenadas aproximadas)
        parques = [
            ("Parque Kennedy", "Miraflores", -12.1211, -77.0297, "Parque céntrico; mascotas con correa."),
            ("Parque El Olivar", "San Isidro", -12.0995, -77.0359, "Bosque de olivos, ideal para paseos tranquilos."),
            ("Campo de Marte", "Jesús María", -12.0700, -77.0430, "Amplias áreas verdes y zona para mascotas."),
            ("Parque Reducto N.° 2", "Miraflores", -12.1290, -77.0230, "Áreas verdes y ciclovía cercana."),
            ("Parque del Amor", "Miraflores", -12.1270, -77.0380, "Malecón con vista al mar."),
            ("Parque de la Amistad", "Santiago de Surco", -12.1340, -76.9930, "Gran parque familiar."),
            ("Parque Mariscal Castilla", "Lince", -12.0870, -77.0350, "Parque tradicional con laguna."),
        ]
        for nombre, distrito, lat, lng, desc in parques:
            db.add(Lugar(nombre=nombre, tipo="parque", distrito=distrito, lat=lat, lng=lng, descripcion=desc))

        P = perfiles

        # ---------------- seguimientos
        sigue = {
            "rocky": ["luna", "toby", "canela", "lola", "chispa", "patitas-sanas", "croqueta-feliz",
                      "segunda-oportunidad", "cola-alegre", "cafe-huellitas"],
            "mishi": ["simba", "kiwi", "patitas-sanas"],
            "luna": ["rocky", "canela", "patitas-sanas"], "toby": ["rocky", "lola", "buen-chico"],
            "canela": ["rocky", "luna", "segunda-oportunidad"], "lola": ["rocky", "canela"],
            "max": ["rocky", "buen-chico"], "simba": ["mishi"], "chispa": ["rocky", "toby"],
            "kiwi": ["mishi"],
        }
        # Seguir es de la cuenta: lo que "sigue" cada mascota demo lo sigue la cuenta de su dueño
        vistos = set()
        for a, lista in sigue.items():
            for b in lista:
                clave = (P[a].usuario_id, P[b].id)
                if P[a].usuario_id != P[b].usuario_id and clave not in vistos:
                    vistos.add(clave)
                    db.add(Seguimiento(usuario_id=P[a].usuario_id, perfil_id=P[b].id))

        # ---------------- publicaciones
        posts = [
            ("luna", 1, "Mañana de sol en El Olivar ☀️ ¿Quién se apunta al paseo del sábado?"),
            ("patitas-sanas", 3, "🩺 Recordatorio: la vacuna antirrábica es anual. Revisa la cartilla de tu mascota y "
                                 "agenda tu cita. Esta semana atendemos sin cita previa de 9 a 12."),
            ("rocky", 5, "Hoy aprendí a abrir la puerta del refrigerador. Mi familia no está tan orgullosa como yo 🐶 #glotón"),
            ("canela", 9, "Hace un año estaba en un refugio. Hoy tengo sofá, familia y una pelota favorita. "
                          "#adopta en @segunda-oportunidad 💛"),
            ("segunda-oportunidad", 14, "🏠 Este fin de semana tenemos jornada de adopción. 12 perritos y 8 gatitos "
                                        "buscan hogar. Todos vacunados y esterilizados."),
            ("toby", 20, "Encontré una galleta debajo del sillón. No preguntaré de cuándo es."),
            ("mishi", 26, "Postura oficial de la casa: la caja vale más que el juguete que venía dentro."),
            ("croqueta-feliz", 30, "Nuevos juguetes interactivos para gatos curiosos 🐱 Delivery en Miraflores, "
                                   "San Isidro y Surquillo."),
            ("lola", 36, "Nadie ronca más fuerte que yo. Es un talento."),
            ("chispa", 44, "Recuerden: los perros sin pelo también necesitamos bloqueador ☀️ #perrosinpelo"),
            ("buen-chico", 50, "Tip de entrenamiento: sesiones cortas (5 minutos) y siempre terminar con un éxito. "
                               "Los premios pequeños funcionan mejor."),
            ("rocky", 60, "Primer día de playa del verano 🌊 #playa #nadador"),
            ("simba", 75, "8 kilos de puro amor y pelo en tu ropa negra."),
            ("kiwi", 90, "Hoy aprendí a silbar el timbre. Ya nadie sabe cuándo es de verdad."),
            ("cafe-huellitas", 7, POST_CAFE),
        ]
        creados = []
        for clave, horas, texto in posts:
            post = Publicacion(perfil_id=P[clave].id, texto=texto, creado=ahora - timedelta(hours=horas))
            db.add(post)
            creados.append(post)
        db.flush()
        likes = {0: ["rocky", "canela", "toby"], 2: ["luna", "lola", "chispa", "toby", "mishi"], 3: ["rocky", "luna"],
                 4: ["rocky", "canela", "luna", "max"], 6: ["simba", "kiwi"], 11: ["luna", "toby", "lola"]}
        for idx, quienes in likes.items():
            for q in quienes:
                db.add(MeGusta(publicacion_id=creados[idx].id, perfil_id=P[q].id))
        comentarios = [
            (0, "rocky", "¡Yo voy! Llevo la pelota 🎾"), (2, "luna", "Jajaja Rocky eres un genio"),
            (2, "toby", "Enséñame, por favor"), (3, "rocky", "¡Qué linda historia, Canela!"),
            (4, "canela", "¡Ahí me adoptaron a mí! Vayan 💛"), (11, "luna", "¡Qué envidia!"),
        ]
        for idx, clave, texto in comentarios:
            db.add(Comentario(publicacion_id=creados[idx].id, perfil_id=P[clave].id, texto=texto,
                              creado=creados[idx].creado + timedelta(minutes=40)))

        # ---------------- calendario
        eventos = [
            ("rocky", "vacuna", "Vacuna antirrábica", 5, "10:30", "Veterinaria Patitas Sanas", 3),
            ("rocky", "veterinaria", "Control anual", 12, "16:00", "Veterinaria Patitas Sanas", 1),
            ("rocky", "desparasitacion", "Desparasitación interna", 33, None, None, 1),
            ("mishi", "grooming", "Baño y corte de uñas", 2, "11:00", None, 0),
            ("mishi", "vacuna", "Vacuna triple felina", 20, "09:00", "Veterinaria Patitas Sanas", 3),
        ]
        for clave, tipo, titulo, dias, hora, lugar, alerta in eventos:
            db.add(Evento(perfil_id=P[clave].id, tipo=tipo, titulo=titulo, fecha=hoy + timedelta(days=dias),
                          hora=hora, lugar=lugar, alerta_dias=alerta))

        # ---------------- anuncios
        anuncios = [
            ("croqueta-feliz", "comercial", "promocion", "20 % en alimento premium",
             "Solo este mes en todas las marcas premium. Delivery gratis desde S/ 120.", "mes"),
            ("clinica-bigotes", "comercial", "servicio", "Chequeo geriátrico para mascotas senior",
             "Evaluación completa para perros y gatos mayores de 7 años.", "mes"),
            ("nutripet", "comercial", "producto", "NutriPet Cachorros",
             "Nutrición balanceada para las primeras etapas. Marca ficticia de demostración.", "semana"),
            ("segunda-oportunidad", "solidario", "adopcion", "Jornada de adopción este sábado",
             "Parque Kennedy, 10:00 a 16:00. Lleva tu DNI y muchas ganas de amar.", None),
            ("patas-unidas", "solidario", "campana_esterilizacion", "Esterilización gratuita",
             "Campaña para perros y gatos. Cupos limitados, inscríbete con anticipación.", None),
            ("patitas-sanas", "solidario", "campana_vacunacion", "Vacunación antirrábica gratuita",
             "Domingo de 9:00 a 13:00 en nuestra sede de Miraflores.", None),
        ]
        for clave, tipo, categoria, titulo, texto, plan in anuncios:
            db.add(Anuncio(perfil_id=P[clave].id, tipo=tipo, categoria=categoria, titulo=titulo, texto=texto,
                           plan=plan, estado="activo", fecha_inicio=hoy - timedelta(days=2),
                           fecha_fin=hoy + timedelta(days=28), impresiones=0, clics=0))
        db.add(Anuncio(perfil_id=P["cola-alegre"].id, tipo="comercial", categoria="servicio",
                       titulo="Primer paseo gratis", texto="Prueba nuestros paseos grupales.", plan="semana",
                       estado="pendiente"))

        # ---------------- notificaciones de bienvenida para la cuenta demo
        db.add(Notificacion(perfil_id=P["rocky"].id, actor_id=P["luna"].id, tipo="seguidor",
                            texto="Luna empezó a seguirte.", enlace="/p/luna", creado=ahora - timedelta(hours=2)))
        db.add(Notificacion(perfil_id=P["rocky"].id, actor_id=P["luna"].id, tipo="pareja",
                            texto="💞 Luna (Golden Retriever) también busca pareja y es de tu misma raza.",
                            enlace="/pareja", creado=ahora - timedelta(hours=1)))

        # ---------------- perdidos y encontrados
        avisos = _avisos_demo(P, vecinos.id, hoy, ahora)
        db.add_all(avisos)
        db.flush()
        _notificar_avisos_demo(db, P["rocky"], avisos, ahora)

        # ---------------- adopciones y catálogos
        _adopciones_y_catalogo_demo(db, P, demo, vecinos, ahora)

        demo.perfil_activo_id = P["rocky"].id
        db.commit()
        print("  Datos de demostración cargados. Entra con el botón «Explorar con la cuenta demo».")


def _adopciones_y_catalogo_demo(db, P: dict, demo: Usuario, vecinos: Usuario, ahora: datetime):
    """Mascotas en adopción del refugio demo, dos solicitudes de ejemplo y catálogos de los negocios demo."""
    refugio = P.get("segunda-oportunidad")
    if refugio:
        mascotas = {}
        for datos in ADOPCIONES_DEMO:
            datos = dict(datos)
            meses, hace_dias = datos.pop("meses"), datos.pop("adoptada_hace_dias", None)
            a = MascotaAdopcion(refugio_id=refugio.id, requisitos=REQUISITOS_DEMO,
                                nacimiento_aprox=nacimiento_desde_edad(meses // 12, meses % 12),
                                adoptado_en=ahora - timedelta(days=hace_dias) if hace_dias else None,
                                creado=ahora - timedelta(days=len(mascotas) * 3 + 1), **datos)
            db.add(a)
            mascotas[a.nombre] = a
        db.flush()
        solicitudes = [
            (vecinos, "Chocolate", "+51 999 000 201",
             "Hola, vivimos en una casa con jardín en Surco y ya tenemos una perrita muy sociable (Lola). Trabajo "
             "desde casa, así que Chocolate tendría compañía todo el día."),
            (demo, "Nala", "+51 999 000 202",
             "Vivo en un departamento con mallas en las ventanas y tengo experiencia con gatos. Me encantaría darle "
             "un hogar a Nala."),
        ]
        for u, nombre, telefono, mensaje in solicitudes:
            s = SolicitudAdopcion(adopcion_id=mascotas[nombre].id, usuario_id=u.id, telefono=telefono,
                                  mensaje=mensaje, creado=ahora - timedelta(hours=5))
            db.add(s)
            db.flush()
            db.add(Notificacion(perfil_id=refugio.id, tipo="adopcion", texto=f"🏡 {u.nombre} quiere adoptar a {nombre}.",
                                enlace="/business/adopciones", clave=f"solicitud:{s.id}", creado=s.creado))
    for clave, lista in PRODUCTOS_DEMO.items():
        if clave in P:
            for tipo, nombre, descripcion, precio in lista:
                db.add(Producto(perfil_id=P[clave].id, tipo=tipo, nombre=nombre, descripcion=descripcion,
                                precio=precio))


def complementar_demo():
    """Agrega a una base demo ya creada los datos de las secciones nuevas. Solo actúa si existen las cuentas
    demo y todavía no hay datos de esa sección."""
    with SessionLocal() as db:
        negocios = db.query(Usuario).filter(Usuario.email == "negocios@pawibook.demo").first()
        vecinos = db.query(Usuario).filter(Usuario.email == "vecinos@pawibook.demo").first()
        if not negocios or not vecinos:
            return
        demo = db.query(Usuario).filter(Usuario.email == DEMO_EMAIL).first()
        if demo and demo.apellido is None:  # bases demo de antes del apellido de la familia
            demo.apellido = APELLIDO_DEMO
            db.commit()
        # Adopciones y catálogos (si el refugio demo existe y aún no hay ninguna adopción ni producto)
        if not db.query(MascotaAdopcion.id).first() and not db.query(Producto.id).first():
            P = {p.handle: p for p in db.query(Perfil).filter(Perfil.usuario_id == negocios.id)}
            demo = db.query(Usuario).filter(Usuario.email == DEMO_EMAIL).first()
            if "segunda-oportunidad" in P and demo:
                P["segunda-oportunidad"].categoria = "refugio"
                _adopciones_y_catalogo_demo(db, P, demo, vecinos, datetime.now())
                db.commit()
                print("  Datos demo agregados: mascotas en adopción y catálogos de productos.")
        if (db.query(Perfil.id).filter(Perfil.categoria == "restaurante").first()
                or db.query(ReportePerdido.id).first()):
            return
        hoy, ahora = date.today(), datetime.now()
        for clave, datos in RESTAURANTES_DEMO:
            if db.query(Perfil.id).filter(Perfil.handle == clave).first():
                continue
            db.add(Perfil(usuario_id=negocios.id, tipo="entidad", categoria="restaurante", handle=clave,
                          pais="Perú", ciudad="Lima", **datos))
        db.flush()
        cafe = db.query(Perfil).filter(Perfil.handle == "cafe-huellitas", Perfil.usuario_id == negocios.id).first()
        if cafe:
            db.add(Publicacion(perfil_id=cafe.id, texto=POST_CAFE, creado=ahora - timedelta(hours=7)))
        P = {p.handle: p for p in db.query(Perfil).filter(Perfil.usuario_id == vecinos.id,
                                                          Perfil.handle.in_(["toby", "canela", "lola"]))}
        if len(P) == 3:
            avisos = _avisos_demo(P, vecinos.id, hoy, ahora)
            db.add_all(avisos)
            db.flush()
            demo = db.query(Usuario).filter(Usuario.email == DEMO_EMAIL).first()
            rocky = db.query(Perfil).filter(Perfil.handle == "rocky").first()
            if demo and rocky and rocky.usuario_id == demo.id:
                _notificar_avisos_demo(db, rocky, avisos, ahora)
        db.commit()
        print("  Datos demo agregados: restaurantes pet friendly y avisos de perdidos/encontrados.")
