ncbldcls_to_femabldcls <- function(
    buildings,
    occup_lookup,
    found_lookup,
    story_lookup
) {
  
  bldfema <- buildings
  bld <- buildings
  
  occcol <- BUILDING_COLUMNS$OccupancyCode
  storycol <- BUILDING_COLUMNS$BuildingStories
  basement_col <- BUILDING_COLUMNS$FoundationCode
  specific_col <- BUILDING_COLUMNS$SpecificOccupancyCode
  
  # Occupancy lookup
  occup_map <- occup_lookup %>%
    select(Code, Type) %>%
    distinct(Code, .keep_all = TRUE)
  
  bldfema <- bldfema %>%
    left_join(occup_map, by = setNames("Code", occcol)) %>%
    mutate(
      "{occcol}" := Type
    ) %>%
    select(-Type)
  
  # Foundation lookup
  found_map <- found_lookup %>%
    select(Code, Type) %>%
    distinct(Code, .keep_all = TRUE)
  
  bldfema <- bldfema %>%
    left_join(found_map, by = setNames("Code", basement_col)) %>%
    mutate(
      "{basement_col}" := Type
    ) %>%
    select(-Type)
  
  # Story lookup
  story_map <- story_lookup %>%
    select(Code, Type) %>%
    distinct(Code, .keep_all = TRUE)
  
  bld <- bld %>%
    left_join(story_map, by = setNames("Code", storycol)) %>%
    mutate(
      "{storycol}" := suppressWarnings(as.numeric(Type))
    ) %>%
    select(-Type)
  
  # Defaults exactly as in Python
  bldfema[[occcol]][is.na(bldfema[[occcol]])] <- "RES1"
  bld[[storycol]][is.na(bld[[storycol]])] <- 1
  bldfema[[basement_col]][is.na(bldfema[[basement_col]])] <- "N"
  
  # ----------------------------------------------------------
  # Reclassify number of stories
  # ----------------------------------------------------------
  
  occ <- as.character(bldfema[[occcol]])
  stories <- as.numeric(bld[[storycol]])
  
  resmask <- !grepl("^RES1|^RES2|^RES3", occ)
  
  # For non-RES1/RES2/RES3 occupancy types
  bldfema[[storycol]] <- as.character(stories)
  
  bldfema[[storycol]][stories > 7 & resmask] <- "H"
  bldfema[[storycol]][stories <= 7 & resmask] <- "M"
  bldfema[[storycol]][stories <= 3 & resmask] <- "L"
  
  # RES1
  bldfema[[storycol]][occ == "RES1" & stories < 3] <- "2"
  bldfema[[storycol]][occ == "RES1" & stories >= 3] <- "3"
  bldfema[[storycol]][occ == "RES1" & stories == 99] <- "S"
  
  # RES2
  bldfema[[storycol]][occ == "RES2"] <- "1"
  
  # RES3
  bldfema[[storycol]][grepl("^RES3", occ)] <- "5"
  bldfema[[storycol]][grepl("^RES3", occ) & stories <= 4] <- "3"
  bldfema[[storycol]][grepl("^RES3", occ) & stories <= 2] <- "1"
  
  # ----------------------------------------------------------
  # Reclassify foundation
  # ----------------------------------------------------------
  
  foundation <- as.character(bldfema[[basement_col]])
  
  bldfema[[basement_col]] <- ifelse(
    grepl("^BASEMENT", foundation),
    "B",
    "N"
  )
  
  # ----------------------------------------------------------
  # Construct FEMA SpecificOccupId
  # ----------------------------------------------------------
  
  occ <- as.character(bldfema[[occcol]])
  
  prefixes <- paste0(
    substr(occ, 1, 1),
    substr(occ, 4, nchar(occ))
  )
  
  relmask <- substr(occ, 1, 3) == "REL"
  
  prefixes[relmask] <- paste0(
    "RE",
    substr(occ[relmask], 4, nchar(occ[relmask]))
  )
  
  bldfema[[specific_col]] <- paste0(
    prefixes,
    bldfema[[storycol]],
    bldfema[[basement_col]]
  )
  
  bldfema
}