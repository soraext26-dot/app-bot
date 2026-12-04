import os
import sqlite3
import discord
from discord.ext import commands

TOKEN = os.getenv("DISCORD_TOKEN")
APPLICATION_CHANNEL_ID = int(os.getenv("APPLICATION_CHANNEL_ID", "0"))
REVIEW_CHANNEL_ID = int(os.getenv("REVIEW_CHANNEL_ID", "0"))
STAFF_ROLE_ID = int(os.getenv("STAFF_ROLE_ID", "0"))
DB_PATH = os.getenv("DB_PATH", "applications.db")

QUESTIONS = [
    ("q1", "What is your age?", "Enter your age.", 100),
    ("q2", "What is your Discord username?", "Include your username.", 100),
    ("q3", "What is your FiveM character name?", "Enter your character name.", 100),
    ("q4", "What timezone are you in?", "Example: EST, CST, GMT.", 100),
    ("q5", "How many hours can you be active each week?", "Give an honest estimate.", 300),
    ("q6", "Why do you want to become staff?", "Explain why you want to join the staff team.", 1000),
    ("q7", "What experience do you have with staffing or roleplay?", "Describe relevant experience.", 1000),
    ("q8", "How would you handle a player who is breaking server rules?", "Explain how you would handle it.", 1000),
]

def db():
    con = sqlite3.connect(DB_PATH)
    con.execute("""CREATE TABLE IF NOT EXISTS applications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        status TEXT NOT NULL,
        message_id INTEGER,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )""")
    con.execute("CREATE TABLE IF NOT EXISTS bot_settings (name TEXT PRIMARY KEY, value TEXT)")
    con.commit()
    return con

def pending_application(user_id):
    with db() as con:
        return con.execute(
            "SELECT id FROM applications WHERE user_id=? AND status='pending'", (user_id,)
        ).fetchone()

class FirstQuestions(discord.ui.Modal, title="Staff Application • Part 1 of 2"):
    def __init__(self, applicant):
        super().__init__(timeout=600)
        self.applicant = applicant
        for key, label, placeholder, limit in QUESTIONS[:5]:
            self.add_item(discord.ui.TextInput(
                label=label, placeholder=placeholder, custom_id=key, max_length=limit,
                required=True,
                style=discord.TextStyle.paragraph if limit > 200 else discord.TextStyle.short
            ))

    async def on_submit(self, interaction):
        answers = {item.custom_id: str(item.value) for item in self.children}
        await interaction.response.send_modal(SecondQuestions(self.applicant, answers))

class SecondQuestions(discord.ui.Modal, title="Staff Application • Part 2 of 2"):
    def __init__(self, applicant, answers):
        super().__init__(timeout=600)
        self.applicant, self.answers = applicant, answers
        for key, label, placeholder, limit in QUESTIONS[5:]:
            self.add_item(discord.ui.TextInput(
                label=label, placeholder=placeholder, custom_id=key, max_length=limit,
                required=True, style=discord.TextStyle.paragraph
            ))

    async def on_submit(self, interaction):
        self.answers.update({item.custom_id: str(item.value) for item in self.children})
        if pending_application(self.applicant.id):
            return await interaction.response.send_message(
                "You already have a pending staff application.", ephemeral=True
            )
        if not REVIEW_CHANNEL_ID:
            return await interaction.response.send_message(
                "The staff review channel is not configured. Contact an administrator.", ephemeral=True
            )
        try:
            channel = interaction.client.get_channel(REVIEW_CHANNEL_ID) or await interaction.client.fetch_channel(REVIEW_CHANNEL_ID)
        except discord.HTTPException:
            return await interaction.response.send_message(
                "I cannot access the staff review channel. Contact an administrator.", ephemeral=True
            )

        with db() as con:
            cur = con.execute("INSERT INTO applications (user_id, status) VALUES (?, 'pending')",
                              (self.applicant.id,))
            app_id = cur.lastrowid

        embed = discord.Embed(
            title="New Staff Application",
            description=f"Applicant: {self.applicant.mention}\nUsername: **{self.applicant}**",
            color=discord.Color.blurple()
        )
        embed.set_thumbnail(url=self.applicant.display_avatar.url)
        for key, label, _, _ in QUESTIONS:
            embed.add_field(name=label, value=self.answers.get(key, "—")[:1024], inline=False)
        embed.set_footer(text=f"Application ID: {app_id} • Status: Pending")

        try:
            message = await channel.send(embed=embed, view=ReviewView())
            with db() as con:
                con.execute("UPDATE applications SET message_id=? WHERE id=?", (message.id, app_id))
        except discord.HTTPException:
            with db() as con:
                con.execute("UPDATE applications SET status='failed' WHERE id=?", (app_id,))
            return await interaction.response.send_message(
                "I couldn't send your application. Contact an administrator.", ephemeral=True
            )
        await interaction.response.send_message(
            "Your staff application was submitted! Staff will review it soon.", ephemeral=True
        )

class ApplyView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Apply for Staff", style=discord.ButtonStyle.primary,
                       emoji="📝", custom_id="staff_application:apply")
    async def apply(self, interaction, button):
        if pending_application(interaction.user.id):
            return await interaction.response.send_message(
                "You already have a pending staff application.", ephemeral=True
            )
        await interaction.response.send_modal(FirstQuestions(interaction.user))

class ReviewView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def review(self, interaction, accepted):
        if not interaction.user.guild_permissions.manage_roles:
            return await interaction.response.send_message(
                "You need Manage Roles permission to review applications.", ephemeral=True
            )
        if not interaction.message.embeds:
            return await interaction.response.send_message("Application details are missing.", ephemeral=True)
        footer = interaction.message.embeds[0].footer.text or ""
        try:
            app_id = int(footer.split("Application ID:")[1].split("•")[0].strip())
        except (IndexError, ValueError):
            return await interaction.response.send_message("Couldn't identify this application.", ephemeral=True)

        with db() as con:
            row = con.execute("SELECT user_id, status FROM applications WHERE id=?", (app_id,)).fetchone()
            if not row:
                return await interaction.response.send_message("Application not found.", ephemeral=True)
            user_id, status = row
            if status != "pending":
                return await interaction.response.send_message(f"This application is already {status}.", ephemeral=True)
            outcome = "accepted" if accepted else "denied"
            con.execute("UPDATE applications SET status=? WHERE id=?", (outcome, app_id))

        guild = interaction.guild
        member = guild.get_member(user_id) if guild else None
        role_note = ""
        if accepted:
            role = guild.get_role(STAFF_ROLE_ID) if guild else None
            if member and role:
                try:
                    await member.add_roles(role, reason=f"Staff application #{app_id} accepted")
                except discord.Forbidden:
                    role_note = " Role assignment failed: check Manage Roles and bot role hierarchy."
                except discord.HTTPException:
                    role_note = " Role assignment failed; assign it manually."
            else:
                role_note = " Applicant or staff role not found; assign the role manually."
        try:
            user = await interaction.client.fetch_user(user_id)
            await user.send(f"Your staff application for **{guild.name if guild else 'the server'}** was {outcome}.")
        except discord.HTTPException:
            pass

        embed = interaction.message.embeds[0]
        embed.color = discord.Color.green() if accepted else discord.Color.red()
        embed.set_footer(text=f"Application ID: {app_id} • Status: {outcome.title()}")
        await interaction.response.edit_message(embed=embed, view=None)
        await interaction.followup.send(f"Application #{app_id} {outcome}.{role_note}", ephemeral=True)

    @discord.ui.button(label="Accept", style=discord.ButtonStyle.success, emoji="✅",
                       custom_id="staff_application:accept")
    async def accept(self, interaction, button):
        await self.review(interaction, True)

    @discord.ui.button(label="Deny", style=discord.ButtonStyle.danger, emoji="❌",
                       custom_id="staff_application:deny")
    async def deny(self, interaction, button):
        await self.review(interaction, False)

class StaffBot(commands.Bot):
    async def setup_hook(self):
        self.add_view(ApplyView())
        self.add_view(ReviewView())
        await self.tree.sync()

intents = discord.Intents.default()
intents.guilds = True
intents.members = True
bot = StaffBot(command_prefix="!", intents=intents)

@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} (ID: {bot.user.id})")
    try:
        channel = bot.get_channel(APPLICATION_CHANNEL_ID) or await bot.fetch_channel(APPLICATION_CHANNEL_ID)
    except discord.HTTPException:
        print("Application channel unavailable; check APPLICATION_CHANNEL_ID.")
        return
    with db() as con:
        row = con.execute("SELECT value FROM bot_settings WHERE name='panel_message_id'").fetchone()
    if row:
        try:
            await channel.fetch_message(int(row[0]))
            return
        except discord.HTTPException:
            pass
    embed = discord.Embed(
        title="Staff Applications",
        description="Want to join the staff team? Press **Apply for Staff** below and complete all 8 questions. Answer honestly and in detail.",
        color=discord.Color.blurple()
    )
    embed.set_footer(text="Staff Team • Applications")
    message = await channel.send(embed=embed, view=ApplyView())
    with db() as con:
        con.execute("INSERT OR REPLACE INTO bot_settings (name, value) VALUES ('panel_message_id', ?)",
                    (str(message.id),))

if not TOKEN:
    raise RuntimeError("Missing DISCORD_TOKEN. Add it in Railway Variables.")
if not APPLICATION_CHANNEL_ID or not REVIEW_CHANNEL_ID or not STAFF_ROLE_ID:
    print("Configuration incomplete: set APPLICATION_CHANNEL_ID, REVIEW_CHANNEL_ID, and STAFF_ROLE_ID in Railway Variables.")
bot.run(TOKEN)
