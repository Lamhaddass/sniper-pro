# SNIPER PRO user guide

## 1. Launch the app on Windows

1. Extract the source ZIP. Install Python 3.11 or later and Node.js 22.12 or later.
2. Run `Setup-Desktop.cmd` for the initial setup, then start the app with `Launch-Desktop.cmd`.
3. Open **Chart Trade** and sign in on the broker’s page. Select a currency pair and check **Market Analysis** for fresh prices.

The app uses your computer’s internet connection. Keep the computer and app running to continue monitoring the market and sending signals. For the packaged edition, download the `SNIPER-PRO-Setup.exe` installer from [GitHub Releases](https://github.com/Lamhaddass/sniper-pro/releases/latest).

## 2. Connect your Telegram bot

1. Open [BotFather](https://t.me/BotFather) in Telegram. Send `/newbot` and follow the prompts to create your bot.
2. In SNIPER PRO, open **Signal settings → Telegram connection → Add key**. Paste your bot token into the secret key field and select **Verify**.
3. Send the `/start …` command shown in SNIPER PRO to your bot in a private chat within five minutes. Return to the app and select **Pair chat**.
4. Select **Send TEST sample** and check that it arrives in your private chat with the bot.

Enter your token only in the app. If it is exposed, issue a new one through BotFather and pair again.

## 3. Connect a Telegram channel (optional)

1. Add the same bot as an administrator of your Telegram channel and grant it permission to **post messages**.
2. Open **Signal settings → Telegram channel**. Enter the channel’s public username, such as `@your_channel`, or public link, such as `https://t.me/your_channel`. Select **Verify**.
3. Enable **Send signals to channel**, then select **Send TEST sample** in the channel section and check that the message arrives.

Once enabled, the same bot delivers eligible signals to your private chat and your channel. The channel must have a public username. Private invitation links and regular groups are unsupported.

## 4. Start signals and read results

1. In **Signal settings**, choose your pairs and a **1M** or **5M** duration. The Manual strategy’s **Indicator agreement** mode offers EMA, RSI and MACD.
2. In **Analysis Engine**, choose the Telegram delivery mode that matches the account open in the chart. **Shadow mode** displays analysis locally and sends no Telegram messages.
3. Set the signal limit and session duration, then select **ON · Start session**. To stop sending new signals, select **OFF · Stop sending**.
4. Open **Automation & results**. **DIRECT** is the result of the initial entry. After a direct loss, the **GALE 1** result appears when the required data becomes available. Signal outcomes use observed chart prices. The user places any broker orders.

Bot and channel messages follow the language selected in SNIPER PRO. New signals use the new language after a change. Result edits use the language of the original signal.

## 5. Troubleshoot delivery

- **Bot test did not arrive:** Check that you sent the pairing command to the correct bot in a private chat, then verify it again.
- **Only the bot received the test:** Check the channel’s public username, the bot’s permission to post and the channel delivery toggle.
- **The test arrived but live signals did not:** Check that the session is ON, the delivery mode matches and the chart prices are current. Delivery requires an eligible closed candle and a fresh observed payout for the matching asset and duration.

