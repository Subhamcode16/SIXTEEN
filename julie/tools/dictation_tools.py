"""Dictation tools for Sixteen to handle cursor typing via paste simulation."""

import asyncio
import pyautogui
import pyperclip
from loguru import logger

async def paste_text_to_cursor(text: str) -> bool:
    """
    Pastes the given text at the current cursor position by:
    1. Saving the current clipboard content.
    2. Copying the new text into the clipboard.
    3. Simulating Ctrl+V keystrokes.
    4. Restoring the original clipboard content.
    """
    logger.info(f"Dictation Tool: Pasting text ({len(text)} chars)...")
    
    try:
        # Save previous clipboard value
        old_clipboard = ""
        try:
            old_clipboard = pyperclip.paste()
        except Exception as e:
            logger.debug(f"Failed to read current clipboard: {e}")
            
        # Copy to clipboard
        pyperclip.copy(text)
        await asyncio.sleep(0.05) # Brief pause for OS clipboard to register
        
        # Simulate Ctrl+V paste
        pyautogui.hotkey('ctrl', 'v')
        await asyncio.sleep(0.1) # Brief pause for paste operation to complete
        
        # Restore clipboard
        if old_clipboard:
            try:
                pyperclip.copy(old_clipboard)
            except Exception as e:
                logger.debug(f"Failed to restore old clipboard: {e}")
                
        return True
    except Exception as e:
        logger.error(f"Failed to paste text: {e}")
        return False
