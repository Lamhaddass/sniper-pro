# Guía de uso de SNIPER PRO

## 1. Iniciar la aplicación en Windows

1. Descomprime el archivo ZIP del código fuente. Instala Python 3.11 o posterior y Node.js 22.12 o posterior.
2. Ejecuta `Setup-Desktop.cmd` para la configuración inicial y, después, abre la aplicación mediante `Launch-Desktop.cmd`.
3. Abre **Chart Trade** e inicia sesión en la página del bróker. Selecciona un par de divisas y comprueba en **Análisis de mercado** que los precios estén actualizados.

La aplicación usa la conexión a Internet de tu equipo. Mantén el equipo encendido y la aplicación abierta para seguir observando el mercado y enviando señales. Para instalar la edición empaquetada, descarga `SNIPER-PRO-Setup.exe` desde las [versiones de GitHub](https://github.com/Lamhaddass/sniper-pro/releases/latest).

## 2. Conectar un bot de Telegram

1. Abre [BotFather](https://t.me/BotFather) en Telegram. Envía `/newbot` y sigue las instrucciones para crear tu bot.
2. En SNIPER PRO, abre **Ajustes de señales → Conexión Telegram → Añadir clave**. Pega el token del bot en el campo de clave secreta y selecciona **Verificar**.
3. En un plazo de cinco minutos, envía el comando `/start …` que muestra SNIPER PRO a tu bot en un chat privado. Vuelve a la aplicación y selecciona **Vincular chat**.
4. Pulsa **Enviar ejemplo TEST** y comprueba que el mensaje llega al chat privado con tu bot.

Introduce el token únicamente en la aplicación. Si el token queda expuesto, genera uno nuevo con BotFather y vuelve a vincular el bot.

## 3. Conectar un canal de Telegram (opcional)

1. Añade el mismo bot como administrador de tu canal de Telegram y dale permiso para **publicar mensajes**.
2. Abre **Ajustes de señales → Canal de Telegram**. Introduce el nombre público del canal, como `@your_channel`, o su enlace público, como `https://t.me/your_channel`. Selecciona **Verificar**.
3. Activa **Enviar señales al canal**. Pulsa **Enviar ejemplo TEST** en la sección del canal y comprueba que llega.

Una vez activado el envío, el mismo bot publica las señales aptas en tu chat privado y en el canal. El canal debe tener un nombre de usuario público. Los enlaces privados de invitación y los grupos habituales no son compatibles.

## 4. Activar las señales y consultar los resultados

1. En **Ajustes de señales**, elige los pares y una duración de **1M** o **5M**. El modo de concordancia de indicadores de la estrategia manual ofrece EMA, RSI y MACD.
2. En los ajustes del motor de análisis, elige el modo de envío a Telegram que corresponda a la cuenta abierta en el gráfico. El **modo sombra (Shadow)** muestra el análisis en la aplicación sin enviar mensajes a Telegram.
3. Define el límite de señales y la duración de la sesión y pulsa **ON · Iniciar sesión**. Para detener el envío de nuevas señales, pulsa **OFF · Detener envío**.
4. Abre **Automatización y resultados**. **DIRECT** indica el resultado de la entrada inicial. Tras una pérdida directa, el resultado **GALE 1** aparece cuando están disponibles los datos necesarios. Los resultados se calculan con los precios observados en el gráfico. El usuario coloca las órdenes en el bróker.

Los mensajes del bot y del canal siguen el idioma seleccionado en SNIPER PRO. Al cambiarlo, las señales nuevas utilizan el nuevo idioma y las actualizaciones conservan el idioma de la señal original.

## 5. Solucionar problemas de envío

- **No llegó la prueba del bot.** Comprueba que enviaste el comando de vinculación al bot correcto en un chat privado y repite la verificación.
- **Solo el bot recibió la prueba.** Comprueba el nombre público del canal, el permiso de publicación y la opción de envío al canal.
- **Llegó la prueba, pero no las señales en directo.** Comprueba que la sesión esté activa, que el modo de envío corresponda a la cuenta y que los precios estén actualizados. El envío requiere una vela cerrada apta y un pago observado reciente para el activo y la duración correspondientes.

