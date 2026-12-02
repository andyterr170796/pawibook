"""Trivia de mascotas por especie: página /trivia y «Pregunta del día» en el inicio.

Cada pregunta es (pregunta, respuesta correcta, [3 respuestas incorrectas], dato). El orden de las opciones se
mezcla al jugar. Son datos generales de cuidado: ante cualquier duda de salud, manda el veterinario.
Para agregar preguntas basta con sumarlas a PREGUNTAS (pruebas/test_trivia.py revisa que estén bien armadas).
"""
import random
from datetime import date

PREGUNTAS_POR_RONDA = 5

# clave -> (nombre del tema, emoji, cómo se nombra al compartir: "la trivia de …")
TEMAS = {
    "perro": ("Perros", "🐶", "perros"),
    "gato": ("Gatos", "🐱", "gatos"),
    "conejo": ("Conejos", "🐰", "conejos"),
    "cuy": ("Cuyes", "🐹", "cuyes"),
    "hamster": ("Hámsters", "🐹", "hámsters"),
    "ave": ("Aves", "🐦", "aves"),
    "pez": ("Peces", "🐠", "peces"),
    "tortuga": ("Tortugas", "🐢", "tortugas"),
    "mezcla": ("De todo un poco", "🐾", "mascotas"),  # preguntas de todas las especies
}

PREGUNTAS = {
    "perro": [
        ("¿Cuál de estas frutas es tóxica para los perros?", "Las uvas y las pasas",
         ["La manzana sin semillas", "El plátano", "La sandía sin pepas"],
         "Las uvas y las pasas pueden causarles una falla renal, incluso en poca cantidad. Si comió, llama a tu "
         "veterinario."),
        ("¿Cuántos dientes tiene un perro adulto?", "42", ["32", "28", "50"],
         "Los cachorros tienen 28 dientes de leche y los cambian por 42 dientes permanentes hacia los 6 o 7 meses."),
        ("¿Qué ingrediente de los chicles y dulces «sin azúcar» es muy peligroso para los perros?", "El xilitol",
         ["La sal", "La harina", "La gelatina"],
         "El xilitol les baja el azúcar de la sangre de golpe y puede dañarles el hígado. Revisa las etiquetas: "
         "también está en algunas pastas dentales y mantequillas de maní."),
        ("¿Cuál es la temperatura normal de un perro?", "Entre 38 y 39 °C",
         ["Entre 36 y 37 °C", "Entre 35 y 36 °C", "Entre 40 y 41 °C"],
         "Es más alta que la nuestra. Si pasa de 39,5 °C o lo notas decaído, consulta a tu veterinario."),
        ("¿Cómo se refrescan principalmente los perros?", "Jadeando",
         ["Sudando por todo el cuerpo", "Moviendo las orejas", "Durmiendo boca arriba"],
         "Sudan muy poco (casi solo por las almohadillas) y eliminan el calor jadeando. Por eso el golpe de calor "
         "es tan peligroso para ellos."),
        ("¿Qué raza de perro es originaria del Perú?", "El perro sin pelo del Perú",
         ["El chihuahua", "El xoloitzcuintle", "El shar pei"],
         "Aparece en cerámicas de culturas preincas como la Moche y la Chimú. El chihuahua y el xoloitzcuintle son "
         "mexicanos, y el shar pei, chino."),
        ("¿Cuál es el sentido más desarrollado de un perro?", "El olfato", ["La vista", "El gusto", "El tacto"],
         "Tienen hasta unos 300 millones de receptores olfativos; las personas, alrededor de 6 millones. ¡Por eso "
         "les encanta olerlo todo en los paseos!"),
        ("¿Cuál de estos es un premio seguro para un perro?", "Un trocito de zanahoria",
         ["Un pedazo de chocolate", "Un poco de cebolla", "Un chicle sin azúcar"],
         "La zanahoria es crujiente y baja en calorías. El chocolate, la cebolla y el xilitol de los chicles son "
         "tóxicos para ellos."),
        ("¿A qué edad suele empezar la vacunación de un cachorro?", "Entre las 6 y 8 semanas",
         ["Al nacer", "Al año", "A los 6 meses"],
         "Luego se refuerza cada pocas semanas hasta los 4 meses, más o menos. Tu veterinario arma el calendario: "
         "anótalo en el Calendario de Pawibook para no olvidar ninguna dosis."),
        ("¿Cuántas horas al día duerme en promedio un perro adulto?", "Entre 12 y 14 horas",
         ["Entre 4 y 6 horas", "8 horas, como las personas", "Más de 20 horas"],
         "Los cachorros y los perros mayores duermen todavía más. Descansar bien es parte de su salud."),
        ("¿Por qué no se le deben dar huesos cocidos a un perro?", "Se astillan y pueden lastimarlo por dentro",
         ["Engordan demasiado", "Le quitan el apetito", "Le manchan los dientes"],
         "Las astillas pueden atorarse o perforarle el estómago o el intestino. Mejor dale mordedores hechos para "
         "perros."),
        ("Hace calor y vas a hacer un trámite rápido. ¿Puedes dejar a tu perro en el auto?",
         "No, ni siquiera unos minutos",
         ["Sí, con las ventanas entreabiertas", "Sí, si está a la sombra", "Sí, si le dejas agua"],
         "Dentro de un auto la temperatura sube muy rápido, aunque haya sombra o una ventana abierta. Puede sufrir "
         "un golpe de calor en minutos."),
        ("Tu perro mueve la cola. ¿Qué significa?", "Que siente una emoción: hay que mirar todo su cuerpo",
         ["Que siempre está feliz", "Que tiene hambre", "Que quiere dormir"],
         "Mover la cola indica emoción o excitación, no siempre alegría. Una cola alta y rígida o un cuerpo tenso "
         "pueden ser señales de alerta."),
        ("¿Cuánto dura aproximadamente la gestación de una perra?", "Unos 2 meses (63 días)",
         ["Un mes", "4 meses", "9 meses"],
         "Dura alrededor de 9 semanas. Si no planeas una camada, conversa con tu veterinario sobre la "
         "esterilización."),
    ],
    "gato": [
        ("¿Cuántas horas al día puede dormir un gato adulto?", "Entre 12 y 16 horas",
         ["Entre 4 y 6 horas", "8 horas", "Las 24 horas"],
         "Son más activos al amanecer y al atardecer, las horas en que sus ancestros salían a cazar."),
        ("¿Cuál de estas plantas es muy peligrosa para los gatos?", "El lirio (azucena)",
         ["La hierba gatera", "El pasto de trigo", "La albahaca"],
         "Todo el lirio, incluso el polen o el agua del florero, puede causarles una falla renal grave. Si lo "
         "mordió, corre al veterinario."),
        ("¿Por qué no conviene darle leche de vaca a un gato adulto?", "Muchos no digieren bien la lactosa",
         ["Les da demasiada energía", "Les cambia el color del pelo", "Les quita el sueño"],
         "Puede causarles diarrea y gases. Lo que sí necesitan siempre es agua fresca."),
        ("¿Qué les pasa a muchos gatos con la hierba gatera?", "Se ponen juguetones o eufóricos un rato",
         ["Se duermen varios días", "Les cambia el color de los ojos", "Les da fiebre"],
         "El efecto dura unos minutos y es inofensivo. No todos reaccionan: depende de sus genes, y los gatitos "
         "pequeños casi nunca lo hacen."),
        ("¿Cuántos dientes tiene un gato adulto?", "30", ["42", "26", "20"],
         "Los gatitos tienen 26 dientes de leche. Revisar sus dientes y encías es parte del chequeo anual."),
        ("Si en casa hay 2 gatos, ¿cuántos areneros se recomiendan?", "3", ["1", "2", "4"],
         "La regla es uno por gato y uno extra, en lugares tranquilos y separados. Así evitas peleas y "
         "«accidentes» fuera de la caja."),
        ("Tu gato se echa y te muestra la panza. ¿Qué suele significar?", "Que se siente seguro contigo",
         ["Que quiere pelear", "Que tiene hambre", "Que está enfermo"],
         "Es una señal de confianza, pero no siempre una invitación a tocarla: a muchos gatos no les gusta que les "
         "acaricien la panza."),
        ("¿Cuándo ronronean los gatos?", "Cuando están a gusto y también cuando sienten dolor o estrés",
         ["Solo cuando están felices", "Solo cuando tienen hambre", "Solo cuando tienen frío"],
         "El ronroneo también les sirve para calmarse. Si ronronea pero está decaído o no come, consulta al "
         "veterinario."),
        ("¿Cuál de estos alimentos es tóxico para los gatos?", "La cebolla y el ajo",
         ["El pollo cocido sin hueso", "La calabaza cocida", "El pescado cocido sin espinas"],
         "La cebolla y el ajo dañan sus glóbulos rojos, crudos, cocidos o en polvo. Cuidado con las sopas y salsas."),
        ("¿Qué es cierto sobre el paracetamol y los gatos?", "Es muy tóxico para ellos, aun en dosis pequeñas",
         ["Es seguro si es dosis de niño", "Les quita el dolor sin riesgo", "Solo es peligroso para gatitos"],
         "Nunca le des medicinas de personas a tu gato sin indicación del veterinario."),
        ("¿Para qué le sirven los bigotes a un gato?", "Para medir espacios y sentir lo que lo rodea",
         ["Solo son decorativos", "Para oír mejor", "Para regular su temperatura"],
         "Los bigotes (vibrisas) detectan cambios mínimos en el aire. Nunca se deben cortar."),
        ("¿A quién le maúllan más los gatos adultos?", "A las personas",
         ["A otros gatos", "A los perros", "A los pájaros"],
         "Entre gatos adultos casi no se maúllan: se comunican con olores y posturas. El maullido lo usan sobre todo "
         "para hablar con nosotros."),
        ("¿Por qué los gatos «amasan» (hacen pancito)?", "Es un gesto de cuando eran bebés y suele indicar bienestar",
         ["Porque tienen frío", "Para afilarse las uñas", "Porque quieren pelear"],
         "Los gatitos amasan a su mamá cuando maman. De adultos lo hacen cuando están relajados y a gusto."),
        ("¿Cuánto dura aproximadamente la gestación de una gata?", "Unos 2 meses (63 a 65 días)",
         ["Un mes", "4 meses", "6 meses"],
         "Una gata puede quedar preñada desde los 4 a 6 meses de edad. Conversa con tu veterinario sobre la "
         "esterilización."),
    ],
    "conejo": [
        ("¿Qué debe ser la base de la alimentación de un conejo?", "Heno ilimitado",
         ["Zanahorias", "Lechuga", "Pan"],
         "El heno debería ser cerca del 80 % de lo que come: cuida su digestión y le desgasta los dientes."),
        ("¿Cómo se le deben dar zanahorias a un conejo?", "Como premio, de vez en cuando",
         ["Como su comida principal", "Nunca, son tóxicas", "Solo cocidas"],
         "Tienen mucha azúcar. Para el día a día son mejores las hojas verdes, como el culantro o las hojas de la "
         "zanahoria."),
        ("¿Los dientes de un conejo dejan de crecer?", "No, crecen toda la vida",
         ["Sí, al año de edad", "Sí, a los 3 meses", "Solo crecen los de abajo"],
         "Por eso necesita masticar heno todo el día. Si deja de comer o babea, que el veterinario revise sus "
         "dientes."),
        ("¿Cómo se carga correctamente a un conejo?", "Sosteniendo su pecho y sus patas traseras",
         ["De las orejas", "Del pellejo del cuello", "De las patas delanteras"],
         "Su columna es frágil: si patalea sin apoyo puede lastimarse. Nunca lo levantes de las orejas."),
        ("¿Qué es un «binky»?", "Un salto con giro que hacen cuando están felices",
         ["Un tipo de heno", "Una enfermedad de la piel", "Un juguete para morder"],
         "Si tu conejo salta y se retuerce en el aire, ¡está feliz!"),
        ("¿Pueden vomitar los conejos?", "No", ["Sí, como los perros", "Solo cuando son bebés", "Solo si comen pasto"],
         "No pueden vomitar, así que todo lo que comen debe ser seguro para ellos. Por eso es tan importante que su "
         "digestión nunca se detenga."),
        ("Tu conejo dejó de comer y de hacer bolitas por varias horas. ¿Qué haces?",
         "Lo llevo al veterinario cuanto antes",
         ["Espero unos días", "Le doy solo agua", "Le doy más zanahorias"],
         "Puede ser una estasis gastrointestinal: su digestión se detuvo. Es una urgencia, no esperes."),
        ("¿Qué son los cecotrofos?", "Bolitas blandas que el conejo vuelve a comer para aprovechar nutrientes",
         ["Un parásito", "Pelos que tragan al acicalarse", "Un tipo de vacuna"],
         "Es normal y necesario: así aprovecha vitaminas y proteínas. Casi nunca los verás, porque se los come "
         "directamente."),
        ("¿Cuánto vive en promedio un conejo bien cuidado?", "Entre 8 y 12 años",
         ["1 o 2 años", "Entre 3 y 4 años", "Más de 25 años"],
         "Adoptar un conejo es un compromiso largo: necesita espacio, compañía y un veterinario que conozca de "
         "conejos."),
        ("¿Es buena idea bañar a un conejo con agua?", "No, se estresan mucho y se limpian solos",
         ["Sí, una vez a la semana", "Sí, con champú de perro", "Sí, todos los días"],
         "Si se ensucia, limpia solo esa zona con un paño húmedo. Mojarlo entero puede enfriarlo y asustarlo mucho."),
    ],
    "cuy": [
        ("¿Qué vitamina necesitan recibir los cuyes en su comida porque no la producen?", "La vitamina C",
         ["La vitamina A", "La vitamina D", "La vitamina B12"],
         "Igual que las personas, no la fabrican: sin ella pueden enfermar de escorbuto. El pimiento es una buena "
         "fuente; tu veterinario te dirá si necesita un suplemento."),
        ("¿Los cuyes prefieren vivir solos o acompañados?", "Acompañados de otro cuy",
         ["Solos", "Con un conejo", "Con un hámster"],
         "Son muy sociables y conversan entre ellos con silbidos y ronroneos. Uno solo puede aburrirse y "
         "estresarse."),
        ("¿Qué hacen los cuyes cuando escuchan que se acerca su comida?", "Silban fuerte",
         ["Ladran", "Siempre se esconden", "Se quedan dormidos"],
         "Ese silbido agudo es su forma de decir «¡aquí estoy, tengo hambre!»."),
        ("¿Qué es el «popcorning» de los cuyes?", "Saltitos de alegría",
         ["Una enfermedad", "Una forma de comer maíz", "Un tipo de pelaje"],
         "Saltan como palomitas de maíz cuando están contentos, sobre todo los más jóvenes."),
        ("¿Cuál debe ser la base de la alimentación de un cuy?", "Heno o pasto de buena calidad",
         ["Maíz", "Pan", "Frutas"],
         "El heno cuida su digestión y le desgasta los dientes. Los pellets y las verduras frescas lo complementan."),
        ("¿Los dientes de los cuyes crecen toda la vida?", "Sí, siempre",
         ["No, dejan de crecer al año", "Solo los de arriba", "Solo cuando son crías"],
         "Masticar heno todo el día los mantiene del largo correcto."),
        ("¿Cuánto vive un cuy como mascota?", "Entre 5 y 8 años", ["1 año", "2 años", "Más de 20 años"],
         "Con buena comida, compañía y espacio para moverse, puede acompañarte muchos años."),
        ("¿Es buena idea que un cuy viva con un conejo?", "No, tienen necesidades distintas",
         ["Sí, son la misma especie", "Sí, siempre se llevan bien", "Solo si son bebés"],
         "Comen distinto, el conejo puede lastimarlo sin querer y pueden contagiarse enfermedades. Lo ideal es "
         "otro cuy."),
    ],
    "hamster": [
        ("¿Cuándo son más activos los hámsters?", "De noche y al atardecer",
         ["Al mediodía", "Solo en la mañana", "Todo el día por igual"],
         "Por eso hacen ruido de noche. Ubica su jaula donde no le dé el sol ni haya mucho bullicio durante el día."),
        ("¿Pueden vivir juntos dos hámsters sirios adultos?", "No, son solitarios y pueden pelear",
         ["Sí, siempre", "Sí, si son hermanos", "Sí, si la jaula es redonda"],
         "El hámster sirio necesita su propio espacio. Juntarlos puede terminar en peleas con heridas graves."),
        ("¿Para qué usan los hámsters las bolsas de sus mejillas?", "Para llevar comida a su escondite",
         ["Para respirar mejor", "Para guardar agua", "Para dormir"],
         "Pueden llenarlas tanto que su cara parece el doble de grande. ¡Luego guardan todo en su despensa!"),
        ("¿Cuánto vive en promedio un hámster?", "Entre 2 y 3 años",
         ["6 meses", "Entre 8 y 10 años", "Más de 15 años"],
         "Aunque su vida es corta, necesita los mismos cuidados y el mismo cariño que cualquier mascota."),
        ("¿Cómo debe ser la rueda de un hámster?", "Grande y lisa, sin barrotes",
         ["Pequeña y con barrotes", "No necesita rueda", "Da igual cómo sea"],
         "Una rueda pequeña le dobla la espalda y una con barrotes puede atraparle las patitas."),
        ("¿Qué es mejor poner en el piso de su jaula?", "Sustrato de papel o celulosa sin perfume",
         ["Aserrín de cedro", "Arena para gatos", "Algodón"],
         "El cedro y el pino sueltan aceites que irritan su respiración, y el algodón puede enredarse en sus patas."),
        ("¿Es buena idea despertar a tu hámster de día para jugar?", "No, se estresa y puede morder",
         ["Sí, así se acostumbra", "Sí, a cualquier hora", "Sí, si está en su rueda"],
         "Respeta su horario: juega con él cuando se despierte solo, al atardecer."),
        ("¿Los dientes del hámster crecen toda la vida?", "Sí",
         ["No", "Solo los de abajo", "Solo hasta los 6 meses"],
         "Necesita roer madera segura o juguetes para roedores para mantenerlos del largo correcto."),
    ],
    "ave": [
        ("¿Qué fruta es muy tóxica para las aves?", "La palta",
         ["La manzana sin semillas", "El plátano", "La papaya"],
         "La palta tiene persina, una sustancia que puede ser mortal para las aves, incluso en poca cantidad."),
        ("¿Por qué es peligroso cocinar con sartenes antiadherentes muy calientes cerca de un ave?",
         "Sus gases pueden intoxicarla gravemente",
         ["La asusta el ruido", "Le da hambre el olor", "No es peligroso"],
         "El teflón sobrecalentado suelta gases que las aves no toleran. Mantenlas lejos de la cocina y ventila "
         "bien."),
        ("En un periquito australiano adulto, ¿qué suele indicar que la cera (la piel sobre el pico) sea azul?",
         "Que es macho", ["Que es hembra", "Que está enfermo", "Que tiene frío"],
         "En las hembras adultas la cera suele ser marrón o beige. Ojo: en algunas variedades de color la regla "
         "cambia."),
        ("¿Cuál es una alimentación más completa para un periquito?", "Semillas o pellets más verduras frescas",
         ["Solo semillas", "Solo pan", "Solo frutas"],
         "Solo semillas es una dieta con mucha grasa y pocas vitaminas. Ofrécele verduras bien lavadas, como "
         "brócoli, pimiento o zanahoria rallada."),
        ("¿A las aves les gusta bañarse?", "Sí, a muchas les encanta",
         ["No, el agua les hace daño", "Solo a los patos", "Solo una vez al año"],
         "Ofrécele un recipiente bajo con agua limpia o un rociador suave. El baño le cuida las plumas."),
        ("¿Para qué sirve el hueso de sepia en la jaula?", "Les da calcio y les ayuda a desgastar el pico",
         ["Es un juguete para dormir", "Limpia el agua", "Ahuyenta a los insectos"],
         "El calcio es clave, sobre todo para las hembras que ponen huevos."),
        ("¿Cuánto puede vivir una cacatúa ninfa bien cuidada?", "Entre 15 y 20 años",
         ["1 o 2 años", "Unos 5 años", "Más de 80 años"],
         "¡Es una compañera para muchos años! Necesita tiempo fuera de la jaula, juguetes y compañía todos los días."),
        ("¿Es buena idea dejar la jaula al sol directo todo el día?", "No, necesita sombra y aire fresco",
         ["Sí, les encanta el calor", "Sí, si tiene agua", "Solo en verano"],
         "Un poco de sol le hace bien, pero siempre con una parte de sombra para refugiarse: puede sufrir un golpe "
         "de calor."),
    ],
    "pez": [
        ("¿Qué es «ciclar» un acuario?", "Dejar que crezcan bacterias buenas antes de poner peces",
         ["Cambiar toda el agua cada día", "Mover el acuario de lugar", "Darle vueltas al filtro"],
         "Esas bacterias transforman los desechos tóxicos (amoníaco y nitritos) en nitratos, que son menos dañinos. "
         "Ciclar puede tomar varias semanas."),
        ("¿Por qué una pecera redonda y pequeña no es buena para un pez dorado (goldfish)?",
         "Crecen mucho y ensucian mucho el agua",
         ["Porque se marean", "Porque les gusta la oscuridad", "Sí es buena para ellos"],
         "Un goldfish puede pasar de 15 cm y vivir más de 10 años. Necesita un acuario amplio con filtro."),
        ("¿Pueden vivir juntos dos peces betta machos?", "No, pelean entre ellos",
         ["Sí, siempre", "Sí, si son de distinto color", "Solo de noche"],
         "Por algo les dicen «peces luchadores de Siam». Cada macho necesita su propio acuario."),
        ("¿Cuánta comida se le da a la mayoría de los peces?",
         "Lo que coman en unos 2 minutos, una o dos veces al día",
         ["Todo lo que quepa en la tapa del frasco", "Un puñado al día", "Una vez a la semana"],
         "La comida que sobra ensucia el agua y los enferma. Es mejor quedarse corto que pasarse."),
        ("¿Qué hay que hacer con el agua del caño antes de ponerla en el acuario?",
         "Quitarle el cloro con un acondicionador",
         ["Nada, ya está lista", "Hervirla y echarla caliente", "Ponerle sal de cocina"],
         "El cloro del agua potable daña las branquias de los peces y mata a las bacterias buenas del filtro."),
        ("¿Cómo se cambia el agua de un acuario?", "Un poco cada semana (entre 10 y 25 %)",
         ["Toda de golpe cada mes", "Nunca se cambia", "Toda el agua cada día"],
         "Los cambios parciales mantienen el agua limpia sin estresar a los peces ni perder las bacterias buenas."),
        ("¿El pez betta necesita agua temperada?", "Sí, es tropical: entre 24 y 28 °C",
         ["No, prefiere agua helada", "Le da igual la temperatura", "Sí, a unos 35 °C"],
         "En invierno, un calentador con termostato lo mantiene sano y activo."),
        ("¿Es cierto que los peces dorados tienen una memoria de 3 segundos?", "No, pueden recordar cosas por meses",
         ["Sí, es un dato científico", "Solo recuerdan colores", "No tienen memoria"],
         "Aprenden horarios, reconocen a quien les da de comer y hasta pueden entrenarse con señales."),
    ],
    "tortuga": [
        ("¿Qué necesita una tortuga para aprovechar el calcio y tener un caparazón sano?",
         "Luz UVB (sol directo o una lámpara especial)",
         ["Agua con sal", "Oscuridad total", "Comer pan"],
         "La luz UVB le permite producir vitamina D3. El vidrio de las ventanas la filtra, así que el sol a través "
         "de la ventana no basta."),
        ("La tortuga de orejas rojas es…", "Semiacuática: necesita agua y una zona seca",
         ["Totalmente terrestre", "Totalmente acuática", "Del desierto"],
         "Nada y come en el agua, pero necesita salir a una plataforma seca para asolearse bajo su lámpara."),
        ("¿Por qué hay que lavarse las manos después de tocar una tortuga?", "Pueden portar salmonela",
         ["Porque sueltan tinta", "Porque su caparazón tiene veneno", "No hace falta"],
         "Aunque se vean sanas, pueden portar esta bacteria. Los niños pequeños deben jugar con ellas siempre con "
         "un adulto."),
        ("¿Cuánto puede vivir una tortuga de orejas rojas bien cuidada?", "Más de 20 años",
         ["1 año", "Unos 3 años", "Solo 6 meses"],
         "Es un compromiso de muchos años: piénsalo bien antes de llevar una a casa."),
        ("¿Se puede soltar una tortuga de orejas rojas en un río, una laguna o un parque?",
         "No, es una especie invasora",
         ["Sí, es lo más natural", "Sí, si ya es grande", "Sí, en verano"],
         "Compite con las especies nativas y puede contagiarles enfermedades. Si ya no puedes cuidarla, busca un "
         "refugio o una familia responsable."),
        ("¿Qué comen principalmente las tortugas terrestres?",
         "Sobre todo plantas: hojas, flores y algo de fruta",
         ["Solo carne", "Pan y leche", "Solo insectos"],
         "Su dieta es sobre todo vegetal y variada. Pregúntale a tu veterinario si necesita un suplemento de "
         "calcio."),
        ("¿Sienten algo las tortugas a través de su caparazón?", "Sí, tiene terminaciones nerviosas",
         ["No, es como una piedra", "Solo cuando hace frío", "Solo las crías"],
         "Sienten el tacto, la presión y el dolor en el caparazón. Trátalo con cuidado y nunca lo pintes."),
        ("¿Una tortuga puede salir de su caparazón?", "No, es parte de su esqueleto",
         ["Sí, cuando crece", "Sí, cuando se baña", "Sí, para dormir"],
         "El caparazón está unido a su columna y a sus costillas: es parte de su cuerpo, como nuestros huesos."),
    ],
}


def _a_dict(especie: str, item: tuple) -> dict:
    pregunta, correcta, incorrectas, dato = item
    return {"especie": especie, "emoji": TEMAS[especie][1], "pregunta": pregunta, "correcta": correcta,
            "incorrectas": list(incorrectas), "dato": dato}


def temas() -> list:
    """Temas para elegir en /trivia: [{clave, nombre, emoji, total}] (la mezcla al final)."""
    lista = []
    for clave, (nombre, emoji, _) in TEMAS.items():
        total = sum(len(v) for v in PREGUNTAS.values()) if clave == "mezcla" else len(PREGUNTAS[clave])
        lista.append({"clave": clave, "nombre": nombre, "emoji": emoji, "total": total})
    return lista


def preguntas(tema: str) -> list:
    """Todas las preguntas de un tema ("mezcla": de todas las especies). El navegador elige y mezcla."""
    if tema == "mezcla":
        return [_a_dict(e, x) for e, lista in PREGUNTAS.items() for x in lista]
    return [_a_dict(tema, x) for x in PREGUNTAS.get(tema, [])]


def tema_de(especie: str) -> str:
    """Tema de trivia para una especie de mascota (si no hay preguntas de esa especie: la mezcla)."""
    return especie if especie in PREGUNTAS else "mezcla"


def pregunta_del_dia(especie: str = None, hoy: date = None) -> dict:
    """La misma pregunta para todo el día (de la especie de la mascota, si hay), con las opciones ya mezcladas."""
    hoy = hoy or date.today()
    tema = tema_de(especie)
    lista = preguntas(tema)
    q = dict(lista[hoy.toordinal() % len(lista)])
    opciones = [q["correcta"]] + q["incorrectas"]
    random.Random(hoy.toordinal()).shuffle(opciones)
    q.update(tema=tema, opciones=opciones)
    return q


def texto_compartir(tema: str, aciertos: int, total: int, enlace: str) -> str:
    """Publicación para compartir el resultado en el inicio."""
    if aciertos == total:
        final = "🏆 ¡Puntaje perfecto!"
    elif aciertos * 2 >= total:
        final = "🎉"
    else:
        final = "🐾 La próxima me sale mejor."
    return (f"🧠 Acerté {aciertos} de {total} en la trivia de {TEMAS[tema][2]} de Pawibook {final} "
            f"¿Te animas a superarme? {enlace}")
