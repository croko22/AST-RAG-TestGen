package org.apache.commons.cli;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

/** Written by hand to check the evaluation commands. It is not a generated test. */
class OptionGroupTest {
    private final Option file = new Option("f", "file", false, "a file");
    private final Option quiet = Option.builder().longOpt("quiet").build();
    private OptionGroup group;

    @BeforeEach
    void setUp() {
        group = new OptionGroup().addOption(file).addOption(quiet);
    }

    @Test
    void listsItsOptions() {
        assertEquals(2, group.getOptions().size());
        assertTrue(group.getNames().contains("f"));
    }

    @Test
    void isRequiredOnlyAfterItIsSet() {
        assertFalse(group.isRequired());
        group.setRequired(true);
        assertTrue(group.isRequired());
    }

    @Test
    void acceptsOneSelectionUntilItIsReset() throws AlreadySelectedException {
        group.setSelected(file);
        group.setSelected(file);
        assertEquals("f", group.getSelected());
        assertThrows(AlreadySelectedException.class, () -> group.setSelected(quiet));
        group.setSelected(null);
        assertNull(group.getSelected());
    }

    @Test
    void usesTheKeyOfAMockedOption() throws AlreadySelectedException {
        Option option = mock(Option.class);
        when(option.getKey()).thenReturn("m");
        group.setSelected(option);
        assertEquals("m", group.getSelected());
    }

    @Test
    void printsShortAndLongNames() {
        assertEquals("[-f a file, --quiet]", group.toString());
    }
}
