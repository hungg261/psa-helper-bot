import math
from typing import List, Dict, Any, Optional, Callable, Awaitable
import discord

class PaginatedSelectView(discord.ui.View):
    def __init__(
        self, 
        items: List[Dict[str, Any]], 
        user_id: int, 
        placeholder: str = "Select an item...", 
        timeout: float = 300.0,
        max_values: int = 1,
        on_select_callback: Optional[Callable[[List[str], discord.Interaction], Awaitable[None]]] = None
    ):
        super().__init__(timeout=timeout)
        self.items = items
        self.user_id = user_id
        self.placeholder = placeholder
        self.max_values = max(1, min(max_values, 25))
        self.on_select_callback = on_select_callback
        
        self.current_page = 0
        self.page_size = 25
        self.total_pages = math.ceil(len(self.items) / self.page_size) if self.items else 1
        
        self.selected_value: Optional[str] = None
        self.selected_values: List[str] = []
        if len(self.items) == 1:
            self.selected_value = str(self.items[0]["value"])
            self.selected_values = [self.selected_value]

        self.select_menu: Optional[discord.ui.Select] = None
        self.prev_button: Optional[discord.ui.Button] = None
        self.next_button: Optional[discord.ui.Button] = None
        self.page_indicator: Optional[discord.ui.Button] = None

        self._build_components()

    def _build_components(self):
        for item in (self.select_menu, self.prev_button, self.page_indicator, self.next_button):
            if item:
                self.remove_item(item)
        
        start_idx = self.current_page * self.page_size
        end_idx = start_idx + self.page_size
        current_batch = self.items[start_idx:end_idx]

        options = []
        for item in current_batch:
            val_str = str(item["value"])
            is_default = val_str in self.selected_values or (len(self.items) == 1)
            options.append(
                discord.SelectOption(
                    label=str(item["label"])[:100],
                    description=str(item.get("description", ""))[:100] if item.get("description") else None,
                    value=val_str,
                    default=is_default
                )
            )

        if not options:
            options.append(discord.SelectOption(label="No options available", value="none"))

        self.select_menu = discord.ui.Select(
            placeholder=f"{self.placeholder} (Page {self.current_page + 1}/{self.total_pages})",
            min_values=1,
            max_values=min(self.max_values, len(options)),
            options=options,
            row=0
        )
        self.select_menu.callback = self._handle_select
        self.add_item(self.select_menu)

        if self.total_pages > 1:
            self.prev_button = discord.ui.Button(
                label="◀", 
                style=discord.ButtonStyle.secondary, 
                disabled=(self.current_page == 0),
                row=1
            )
            self.prev_button.callback = self._handle_prev

            self.page_indicator = discord.ui.Button(
                label=f"{self.current_page + 1}/{self.total_pages}", 
                style=discord.ButtonStyle.secondary, 
                disabled=True,
                row=1
            )

            self.next_button = discord.ui.Button(
                label="▶", 
                style=discord.ButtonStyle.secondary, 
                disabled=(self.current_page == self.total_pages - 1),
                row=1
            )
            self.next_button.callback = self._handle_next

            self.add_item(self.prev_button)
            self.add_item(self.page_indicator)
            self.add_item(self.next_button)

    async def _handle_select(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("You cannot interact with this menu.", ephemeral=True)
            return

        start_idx = self.current_page * self.page_size
        end_idx = start_idx + self.page_size
        current_page_values = {str(item["value"]) for item in self.items[start_idx:end_idx]}
        previous_page_values = [value for value in self.selected_values if value not in current_page_values]
        self.selected_values = (previous_page_values + list(self.select_menu.values))[:self.max_values]
        self.selected_value = self.selected_values[0]
        self._build_components()
        await interaction.response.edit_message(view=self)

        if self.on_select_callback:
            await self.on_select_callback(self.selected_values, interaction)

    async def _handle_prev(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("You cannot interact with this menu.", ephemeral=True)
            return

        if self.current_page > 0:
            self.current_page -= 1
            self._build_components()
            await interaction.response.edit_message(view=self)

    async def _handle_next(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("You cannot interact with this menu.", ephemeral=True)
            return

        if self.current_page < self.total_pages - 1:
            self.current_page += 1
            self._build_components()
            await interaction.response.edit_message(view=self)